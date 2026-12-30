"""Bouwlaag van de plattegrond: muren, deuren, ramen en inrichting.

Naast :pymod:`kassa.services.tafelplan` (de tafels, waar geld aan hangt) staat
hier alles waar geen bestelling aan vastzit: de zaal zelf. Dat is bewust een
aparte module, want de bouwlaag is puur tekenwerk en mag nooit met een lopende
bestelling kunnen knoeien.

Waarheids-contract:

- ``save_elements`` is de enige weg waarlangs bouwelementen ontstaan of
  verdwijnen. De meegestuurde lijst is de hele zaal: wat er niet in staat wordt
  verwijderd. Tafels blijven ongemoeid, die lopen via het tafelplan.
- Alles staat in vloer-eenheden (``FLOOR_WIDTH`` bij ``FLOOR_HEIGHT``). De
  service knipt elk punt binnen die grenzen, zodat een element nooit half buiten
  de vloer kan liggen, ook niet als de client iets raars stuurt.
- Een lijn zonder lengte (begin gelijk aan eind) wordt geweigerd: dat is geen
  muur maar een vergissing.
- De zaal opslaan is een gebruikersactie en schrijft ``log_activity``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils.translation import gettext

from core.services.activity_log import log_activity
from kassa.models import (
    FLOOR_COLOR_VALUES,
    FLOOR_HEIGHT,
    FLOOR_MAX,
    FLOOR_MIN,
    FLOOR_SHAPE_VALUES,
    FLOOR_WIDTH,
    FloorElement,
    KassaSettings,
)

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from core.models import Tenant

_TARGET_TYPE = "floor_element"


class FloorPlanError(Exception):
    """Deze bouw-actie mag niet (fail-closed; wordt een nette 400)."""


def floor_size(*, tenant: Tenant) -> tuple[int, int]:
    """De afmeting van de zaal in vloer-eenheden; zonder instelling de standaard."""
    instelling = KassaSettings.objects.filter(tenant=tenant).first()
    if instelling is None:
        return FLOOR_WIDTH, FLOOR_HEIGHT
    return instelling.floor_width, instelling.floor_height


def floor_shape(*, tenant: Tenant) -> str:
    """De vorm van de zaal: rechthoekig of rond."""
    instelling = KassaSettings.objects.filter(tenant=tenant).first()
    return instelling.floor_shape if instelling is not None else "rechthoek"


def save_floor_size(
    *, tenant: Tenant, actor: User, breedte: int, diepte: int, vorm: str = "rechthoek"
) -> tuple[int, int, str]:
    """Zet de afmeting en de vorm van de zaal. Buiten de grenzen weigert (fail-closed).

    Bestaande muren en tafels houden hun plek in meters: het meetlint verandert
    niet, alleen hoe ver de vloer doorloopt. Wat buiten de nieuwe zaal valt blijft
    staan waar het staat, dus verkleinen is terug te draaien door weer te vergroten.

    Bij een ronde zaal is de vloer een ovaal binnen dezelfde breedte en diepte;
    even breed als diep geeft een cirkel. Wat opgeslagen wordt, wordt geknipt op
    de rechthoek eromheen, niet op de ovaal: dat scheelt rekenwerk en de hoeken
    zijn toch niet bereikbaar op het scherm.
    """
    if not (FLOOR_MIN <= breedte <= FLOOR_MAX and FLOOR_MIN <= diepte <= FLOOR_MAX):
        raise FloorPlanError(gettext("Die zaalmaat kan niet."))
    if vorm not in FLOOR_SHAPE_VALUES:
        raise FloorPlanError(gettext("Onbekende zaalvorm."))

    instelling, _ = KassaSettings.objects.get_or_create(tenant=tenant)
    instelling.floor_width = breedte
    instelling.floor_height = diepte
    instelling.floor_shape = vorm
    instelling.save(update_fields=["floor_width", "floor_height", "floor_shape"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="zaalmaat_gewijzigd",
        target_type=_TARGET_TYPE,
        target_id=0,
        target_label=f"{breedte} bij {diepte} eenheden, {vorm}",
    )
    return breedte, diepte, vorm


def list_elements(*, tenant: Tenant) -> list[FloorElement]:
    """Alle bouwelementen van de tenant, in tekenvolgorde."""
    return list(FloorElement.objects.for_tenant(tenant))


def element_state(element: FloorElement) -> dict[str, Any]:
    """Wat de tekenlaag van een element moet weten."""
    staat: dict[str, Any] = {
        "id": element.pk,
        "kind": element.kind,
        "x1": element.x1,
        "y1": element.y1,
        "x2": element.x2,
        "y2": element.y2,
        "label": element.label,
        "color": element.color,
        "flip": element.flip,
    }
    if element.is_lijn:
        staat["lengte_meter"] = element.lengte_meter
    return staat


def save_elements(
    *, tenant: Tenant, actor: User, elementen: list[dict[str, Any]]
) -> list[FloorElement]:
    """Sla de hele bouwlaag op: muren, deuren, ramen en inrichting.

    De lijst is de volledige zaal; ontbrekende elementen worden verwijderd.
    Tafels raakt deze functie niet aan.
    """
    with transaction.atomic():
        bestaand = {e.pk: e for e in FloorElement.objects.for_tenant(tenant).select_for_update()}
        gehouden = {int(rij["id"]) for rij in elementen if rij.get("id") is not None}

        for pk, element in bestaand.items():
            if pk not in gehouden:
                element.delete()

        breedte, diepte = floor_size(tenant=tenant)
        bewaard = [
            _upsert_element(tenant=tenant, rij=rij, bestaand=bestaand, vloer=(breedte, diepte))
            for rij in elementen
        ]

        log_activity(
            tenant=tenant,
            actor=actor,
            action="zaal_opgeslagen",
            target_type=_TARGET_TYPE,
            target_id=0,
            target_label=f"{len(bewaard)} element(en)",
        )
    return bewaard


def _upsert_element(
    *,
    tenant: Tenant,
    rij: dict[str, Any],
    bestaand: dict[int, FloorElement],
    vloer: tuple[int, int],
) -> FloorElement:
    """Werk een bestaand element bij of maak een nieuw; geeft het element terug."""
    velden = _velden_uit(rij, vloer)
    element_id = rij.get("id")
    if element_id is not None and int(element_id) in bestaand:
        element = bestaand[int(element_id)]
        for veld, waarde in velden.items():
            setattr(element, veld, waarde)
        element.save(update_fields=[*velden.keys(), "updated_at"])
        return element
    return FloorElement.objects.create(tenant=tenant, **velden)


def _velden_uit(rij: dict[str, Any], vloer: tuple[int, int]) -> dict[str, Any]:
    """Maak de opslag-velden uit een plan-regel; knipt punten binnen de zaal."""
    kind = rij["kind"]
    x1 = _binnen(rij["x1"], vloer[0])
    y1 = _binnen(rij["y1"], vloer[1])
    x2 = _binnen(rij["x2"], vloer[0])
    y2 = _binnen(rij["y2"], vloer[1])
    if kind in FloorElement.KIND_LIJN and (x1, y1) == (x2, y2):
        raise FloorPlanError(gettext("Een muur zonder lengte kan niet."))
    kleur = str(rij.get("color", ""))
    if kleur not in FLOOR_COLOR_VALUES:
        raise FloorPlanError(gettext("Onbekende kleur."))
    return {
        "kind": kind,
        "x1": x1,
        "y1": y1,
        "x2": x2,
        "y2": y2,
        "label": str(rij.get("label", ""))[:40],
        "color": kleur,
        "flip": bool(rij.get("flip", False)),
    }


def _binnen(waarde: Any, maximum: int) -> int:
    """Knip een coordinaat binnen de vloer; fail-closed tegen rare invoer."""
    try:
        getal = int(waarde)
    except (TypeError, ValueError) as exc:
        raise FloorPlanError(gettext("Ongeldige plek op de vloer.")) from exc
    return max(0, min(maximum, getal))
