"""Held-cart service: een kassa-mandje opslaan als los kladje ("tafel").

De servicelaag van de parked-sale (``docs/features/kassa-tafel-opslaan.md``):
opslaan, lijsten, weggooien en terugladen. Fail-closed en tenant-gescoopt; elke
betekenisvolle actie schrijft een ``log_activity``-regel (audit + support-snapshot).

Resume-semantiek v1 = delete-on-resume: terugladen verwijdert het kladje onder een
rij-lock (``select_for_update``), zodat twee kassa's niet hetzelfde kladje dubbel
grijpen. Een held-cart is bewust geen ``Order`` en levert geen omzet; afrekenen
blijft ``kassa.services.checkout.checkout_counter_sale``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from django.db import transaction
from django.utils.translation import gettext

from core.services.activity_log import log_activity
from kassa.models import HeldCart

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from core.models import Tenant

_TARGET_TYPE = "held_cart"


@dataclass(frozen=True)
class ResumeResult:
    """Het resultaat van een teruglaad-actie: de regels + het label van het kladje."""

    lines: list[dict[str, Any]]
    label: str


def save_held_cart(
    *,
    tenant: Tenant,
    cashier: User,
    label: str,
    lines: list[dict[str, Any]],
) -> HeldCart:
    """Sla het huidige mandje op als kladje onder *label*.

    Fail-closed: een leeg label (na strippen) of lege ``lines`` wordt geweigerd
    met ``ValueError`` (een leeg kladje is zinloos en zou de lijst vervuilen).
    """
    schoon_label = (label or "").strip()
    if not schoon_label:
        raise ValueError(gettext("Een tafel-label is verplicht."))
    if not lines:
        raise ValueError(gettext("Een leeg mandje kan niet worden opgeslagen."))

    with transaction.atomic():
        held_cart = HeldCart.objects.create(
            tenant=tenant,
            cashier=cashier,
            label=schoon_label,
            lines=lines,
        )
        log_activity(
            tenant=tenant,
            actor=cashier,
            action="tafel_opgeslagen",
            target_type=_TARGET_TYPE,
            target_id=held_cart.pk,
            target_label=schoon_label,
        )
    return held_cart


def list_held_carts(*, tenant: Tenant) -> list[HeldCart]:
    """Geef de openstaande (nog niet hervatte) kladjes van *tenant*, nieuwste eerst."""
    # audit: geen gebruikersactie - read-only lijst, schrijft niets.
    return list(
        HeldCart.objects.for_tenant(tenant).filter(resumed_at__isnull=True).order_by("-created_at")
    )


def discard_held_cart(
    *,
    tenant: Tenant,
    held_cart_id: int,
    actor: User,
) -> None:
    """Gooi een kladje weg (tenant-gescoopt). Onbekend id -> ``ValueError``."""
    with transaction.atomic():
        held_cart = _lock_for_tenant(tenant, held_cart_id)
        label = held_cart.label
        held_cart.delete()
        log_activity(
            tenant=tenant,
            actor=actor,
            action="tafel_weggegooid",
            target_type=_TARGET_TYPE,
            target_id=held_cart_id,
            target_label=label,
        )


def resume_held_cart(
    *,
    tenant: Tenant,
    held_cart_id: int,
    actor: User,
) -> ResumeResult:
    """Laad een kladje terug en verwijder het (delete-on-resume v1).

    Tenant-gescoopt en onder een rij-lock, zodat twee apparaten niet hetzelfde
    kladje grijpen. Onbekend/al-weg -> ``ValueError``.
    """
    with transaction.atomic():
        held_cart = _lock_for_tenant(tenant, held_cart_id)
        result = ResumeResult(lines=held_cart.lines, label=held_cart.label)
        held_cart.delete()
        log_activity(
            tenant=tenant,
            actor=actor,
            action="tafel_hervat",
            target_type=_TARGET_TYPE,
            target_id=held_cart_id,
            target_label=result.label,
        )
    return result


def _lock_for_tenant(tenant: Tenant, held_cart_id: int) -> HeldCart:
    """Haal een kladje tenant-gescoopt op met rij-lock, of ``ValueError``."""
    try:
        held_cart = HeldCart.objects.select_for_update().for_tenant(tenant).get(pk=held_cart_id)
    except HeldCart.DoesNotExist as exc:
        raise ValueError(gettext("Tafel niet gevonden.")) from exc
    return cast("HeldCart", held_cart)
