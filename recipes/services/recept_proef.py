"""Proeven van een recept (ADR-0023, PLAN_RECEPT_VERSIES COMMIT_B4).

Een proef is een ``RecipeVersion`` met status ``proef``: een snapshot die de live tabellen niet
raakt. Opslaan rekent als een echte opslag ("proefopslag"): in een transactie die daarna wordt
teruggedraaid, wordt eerst de proef zelf hersteld en daarna de invoer van het scherm erop
opgeslagen met de bestaande services. De stand die dat oplevert wordt de snapshot. Zo gelden alle
validaties en normalisaties, en komt wat niet in de invoer zit van de proef (niet van live).

Elke schrijvende stap vergrendelt eerst het recept (``select_for_update``) en controleert de
status daarna opnieuw: een dubbele klik geeft een nette weigering. Opslaan en in gebruik nemen
vragen daarnaast de ``bijgewerkt`` die het scherm zag; is de proef sindsdien elders opgeslagen,
dan weigeren ze met ProefVerouderd (409).

Een gewijzigd subrecept wordt een kindproef (``recept_subrecept``, B7). Grenzen: een proef maakt
geen nieuw inline subrecept en geen nieuwe categorie; dat geeft een ValidationError met uitleg.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils.translation import gettext as _

from core.logging import get_logger
from core.services.activity_log import log_activity
from recipes.models import Recipe, RecipeCategory
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.recept_eenheid import beginkeuze
from recipes.services.recept_versie import (
    bouw_snapshot,
    herstel_snapshot,
    huidige_versie,
    leg_live_vast,
    vergelijk_snapshots,
)

MAX_TUSSENSTANDEN = 20

logger = get_logger(__name__)


class _Terugdraaien(Exception):
    """Draait de proefopslag terug."""


class ProefVerouderd(ValidationError):
    """De proef is na het laden elders opgeslagen."""


def vergrendel(recipe: Recipe) -> Recipe:
    """Vergrendel het recept voor de rest van de transactie (één schrijver per recept)."""
    vergrendeld: Recipe = Recipe.objects.select_for_update().get(
        pk=recipe.pk, tenant_id=recipe.tenant_id
    )
    return vergrendeld


def versie_in_gebruik(recipe: Recipe, *, actor: Any = None) -> RecipeVersion:
    """De versie in gebruik; maakt v1 van dit recept aan als het nog geen versies heeft."""
    versie = huidige_versie(recipe)
    if versie is None:
        versie = leg_live_vast(recipe, actor=actor)
    return versie  # type: ignore[no-any-return]


def _volgend_nummer(recipe: Recipe) -> int:
    return (recipe.versions.aggregate(m=Max("nummer"))["m"] or 0) + 1


def _herlaad_proef(proef: RecipeVersion, toegestaan: tuple[str, ...], fout: str) -> RecipeVersion:
    """Vergrendel recept, subrecepten van de kindproeven en de proef; status opnieuw toetsen.

    Een kindproef (``hoort_bij``) is alleen via zijn hoofdproef te wijzigen: zo valt een
    subreceptwijziging altijd onder de stale-guard van de proef die de bakker ziet.
    """
    vergrendel(proef.recipe)
    vers: RecipeVersion = RecipeVersion.objects.select_for_update().get(
        pk=proef.pk, tenant_id=proef.tenant_id
    )
    if vers.hoort_bij_id:
        raise ValidationError(_("Een gewijzigd subrecept gaat mee met zijn hoofdrecept."))
    if vers.status not in toegestaan:
        raise ValidationError(fout)
    kind_recepten = sorted(
        set(vers.kindproeven.values_list("recipe_id", flat=True)), key=lambda pk: pk
    )
    for pk in kind_recepten:  # vaste volgorde: geen deadlock tussen twee hoofdproeven
        Recipe.objects.select_for_update().get(pk=pk, tenant_id=vers.tenant_id)
    list(vers.kindproeven.select_for_update())
    return vers


def maak_proef(
    recipe: Recipe,
    naam: str,
    *,
    basis: RecipeVersion | None = None,
    actor: Any = None,
    request: Any = None,
) -> RecipeVersion:
    """Nieuwe proef met *naam*, gebaseerd op *basis* (standaard de versie in gebruik).

    Zonder basis bouwt de proef op het live recept: wijkt dat af van de versie in gebruik, dan
    wordt die stand eerst vastgelegd (``leg_live_vast``). Terugzetten naar een eerdere versie =
    een proef op basis van die versie; er wordt nooit direct overschreven.
    """
    naam = (naam or "").strip()
    if not naam:
        raise ValidationError(_("Geef de proef een naam."))
    if basis is not None and basis.recipe_id != recipe.pk:
        raise ValidationError(_("Deze versie hoort niet bij dit recept."))
    with transaction.atomic():
        recipe = vergrendel(recipe)
        if basis is None:
            basis = leg_live_vast(recipe, actor=actor, request=request)
        proef = RecipeVersion.objects.create(
            tenant=recipe.tenant,
            recipe=recipe,
            nummer=_volgend_nummer(recipe),
            status=RecipeVersionStatus.PROEF,
            naam=naam[:80],
            basis=basis,
            snapshot=basis.snapshot,
            # g of kg: de keuze van nu; een klik in de proef blijft daarna in de proef.
            eenheden=beginkeuze(recipe, basis),
            gemaakt_door=actor if getattr(actor, "is_authenticated", False) else None,
        )
        # Op basis van een eerdere versie ("zet terug"): meteen laten zien wat er terugkomt.
        proef.wijzigingen = _wijzigingen(proef)
        if proef.wijzigingen:
            proef.save(update_fields=["wijzigingen"])
        log_activity(
            tenant=recipe.tenant,
            actor=actor,
            action="recipe_trial_created",
            target_type="recipe",
            target_id=recipe.pk,
            target_label=f"{recipe.name}: {proef.naam}"[:200],
            request=request,
        )
    return proef


def categorie_van_proef(recipe: Recipe, structuur: dict[str, Any]) -> tuple[int | None, bool]:
    """Categorie zoals de gewone opslag, maar zonder een nieuwe categorie aan te maken.

    Weigert ook een nieuw inline subrecept: wat een proef niet maakt, valt hier af vóórdat er
    iets wordt aangemaakt (ook geen nieuwe ingrediënten).
    """
    if structuur.get("nieuw_subrecept"):
        raise ValidationError(
            _("Een proef maakt geen nieuw subrecept. Maak het eerst als eigen recept.")
        )
    if structuur.get("clear_category"):
        return None, True
    if structuur.get("category_id"):
        return int(structuur["category_id"]), False
    naam = (structuur.get("category_name") or "").strip()
    if not naam:
        return None, False
    categorie = RecipeCategory.objects.filter(tenant=recipe.tenant, name__iexact=naam).first()
    if categorie is None:
        raise ValidationError(_("Een proef maakt geen nieuwe categorie. Maak hem eerst aan."))
    return categorie.pk, False


def _wijzigingen(proef: RecipeVersion) -> list[dict[str, Any]]:
    """Wat de proef verandert tegenover de versie die nu gebakken wordt, met grammen erbij.

    Tegenover de versie in gebruik, niet de basis: in gebruik nemen verandert precies dat. Een
    "terug naar v1"-proef heeft v1 als basis en toonde daardoor niets (testbakkerij, 26 nov
    2026). Zonder versie in gebruik geldt de basis.
    """
    from recipes.services.recept_versie_grammen import grammen_van_versie, met_grammen

    ref = huidige_versie(proef.recipe) or proef.basis
    if ref is None or ref.pk == proef.pk:
        return []
    verschillen = vergelijk_snapshots(ref.snapshot, proef.snapshot)
    if not verschillen:
        return []
    try:
        kinderen = {
            str(k.get("naam", "")): k["child_recipe_id"]
            for snap in (ref.snapshot, proef.snapshot)
            for k in snap.get("koppelingen", [])
            if k.get("child_recipe_id")
        }
        return met_grammen(
            verschillen,
            proef.recipe_id,
            grammen_van_versie(ref),
            grammen_van_versie(proef),
            kinderen,
        )
    except (ValidationError, ValueError, ArithmeticError, ObjectDoesNotExist) as exc:
        # De grammen zijn extra uitleg; een versie die niet meer terug te zetten is mag het
        # opslaan van de proef niet tegenhouden (koude blik 26 nov 2026).
        logger.warning("receptversie_grammen_mislukt", versie_id=proef.pk, fout=str(exc))
        return verschillen


def ververs_open_proeven(recipe: Recipe) -> int:
    """Reken de wijzigingen van de open proeven en de geplande versie van *recipe* opnieuw uit.

    De proefchip staat altijd tegenover de versie in gebruik (productowner "3a", 10 dec 2026). De
    wijzigingen worden bij het opslaan bewaard; gaat er daarna een andere versie in gebruik, dan
    vergeleken ze nog met de vorige. Kindproeven vergelijken met hun eigen basis en blijven
    staan. Geeft het aantal bijgewerkte versies.
    """
    # audit: geen gebruikersactie - afgeleide uitleg; het in gebruik nemen zelf is gelogd
    open_ = recipe.versions.filter(
        status__in=[RecipeVersionStatus.PROEF, RecipeVersionStatus.GEPLAND],
        hoort_bij__isnull=True,
    )
    bijgewerkt = 0
    for proef in open_:
        nieuw = _wijzigingen(proef)
        if nieuw != proef.wijzigingen:
            proef.wijzigingen = nieuw
            proef.save(update_fields=["wijzigingen"])
            bijgewerkt += 1
    return bijgewerkt


def maak_nieuwe_ingredienten(recipe: Recipe, structuur: dict[str, Any]) -> None:
    """Maak nieuw getypte ingrediënten echt aan, buiten de teruggedraaide proefopslag.

    Een ingrediënt hoort bij de bakkerij, niet bij het recept. Zonder deze stap ontstond het
    alleen binnen de proefopslag en verwees de snapshot daarna naar een id dat niet bestaat
    (Ruben, Zaaikamer, 3 dec 2026: toerboter en twee meelsoorten weg).
    """
    from recipes.services.ingredient_crud import get_or_create_ingredient

    namen = [
        i.ingredient_name
        for i in structuur.get("ingredient_inputs") or []
        if not getattr(i, "ingredient_id", None)
    ]
    for kind in structuur.get("modified_child_recipes") or []:
        namen += [
            str(i.get("ingredient_name") or "")
            for i in kind.get("ingredients") or []
            if not i.get("ingredient_id")
        ]
    for naam in {n.strip() for n in namen if n and n.strip()}:
        get_or_create_ingredient(recipe.tenant, naam)


@contextmanager
def proefstand(
    proef: RecipeVersion,
    structuur: dict[str, Any],
    productie: dict[str, Any],
    producten: list[dict[str, Any]] | None = None,
) -> Iterator[Recipe]:
    """Zet de proef met de invoer van het scherm in de live tabellen, binnen een transactie.

    Eerst de bestaande kindproeven op hun subrecept, dan de proef zelf, dan de invoer erop met de
    gewone opslagservices. De aanroeper leest binnen het ``with``-blok de stand (snapshot of
    rekenblad) en moet de transactie zelf terugdraaien door een uitzondering te gooien. Gedeeld
    door de proefopslag en het voorbeeld van een proef (ADR-0027): wat het scherm tijdens het
    wijzigen van een proef toont, is zo precies wat "proef opslaan" bewaart.

    *structuur* bevat de geparste invoer (zoals de structuur-view die maakt): name,
    ingredient_inputs, component_inputs, notes, input_mode, prep_time_hours, category_id,
    category_name, clear_category, preparation_steps, modified_child_recipes en
    nieuw_subrecept.

    *producten*: de stuks per batch en gewichten per stuk die de bakker in de proef typte
    (``zet_producten_in_proef``); ze komen na de productievelden, zodat ze gelden voor de stand
    (per batch of per stuk) die de proef dan heeft.
    """
    from recipes.services.productgewicht import zet_producten_in_proef
    from recipes.services.recept_opslaan import sla_recept_op
    from recipes.services.recept_subrecept import actieve_kindproeven

    recipe = proef.recipe
    category_id, clear_category = categorie_van_proef(recipe, structuur)
    with transaction.atomic():
        for kind in actieve_kindproeven(proef):
            herstel_snapshot(kind.recipe, kind.snapshot)
        herstel_snapshot(recipe, proef.snapshot)
        recipe.refresh_from_db()
        # Zoals opslaan (R12b): structuur en productie samen door ``sla_recept_op``.
        sla_recept_op(
            recipe,
            recipe.tenant,
            {
                "name": structuur["name"],
                "ingredient_inputs": structuur.get("ingredient_inputs"),
                "component_inputs": structuur.get("component_inputs"),
                "notes": recipe.notes if structuur.get("notes") is None else structuur["notes"],
                "input_mode": structuur.get("input_mode", "gram"),
                "prep_time_hours": structuur.get("prep_time_hours"),
                "category_id": category_id,
                "clear_category": clear_category,
                "modified_child_recipes": structuur.get("modified_child_recipes"),
                "preparation_steps": structuur.get("preparation_steps"),
                "weiger_zonder_hoeveelheid": True,
                "gedeelde_kinderen": True,
            },
            productie or None,
            loaded_updated_at=recipe.updated_at,
        )
        recipe.refresh_from_db()
        if producten:
            zet_producten_in_proef(recipe, producten)
        yield recipe


def _proefopslag(
    proef: RecipeVersion,
    structuur: dict[str, Any],
    productie: dict[str, Any],
    producten: list[dict[str, Any]] | None = None,
    getypt: list[dict[str, Any]] | None = None,
    kop: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    """Proef herstellen, invoer erop opslaan, snapshots nemen; alles teruggedraaid.

    Returns: (snapshot hoofdrecept, {subrecept-id: snapshot}) voor elk subrecept dat in deze
    opslag of eerder in de proef gewijzigd is.
    """
    from recipes.services.proef_getypt import getypte_proefstand
    from recipes.services.recept_getypt import kinderen_van
    from recipes.services.recept_subrecept import actieve_kindproeven

    categorie_van_proef(proef.recipe, structuur)  # weigert vóórdat er ingrediënten ontstaan
    maak_nieuwe_ingredienten(proef.recipe, structuur)
    gewijzigd = {int(c["recipe_id"]) for c in structuur.get("modified_child_recipes") or []}
    if getypt is not None:
        gewijzigd = set(kinderen_van(getypt))
    kind_ids = gewijzigd | {k.recipe_id for k in actieve_kindproeven(proef)}
    uitkomst: dict[str, Any] = {}
    kind_uitkomst: dict[int, dict[str, Any]] = {}
    stand = (
        getypte_proefstand(proef, getypt, producten, kop)
        if getypt is not None
        else proefstand(proef, structuur, productie, producten)
    )
    try:
        with stand as recipe:
            uitkomst = bouw_snapshot(recipe)
            for kind_recept in Recipe.objects.filter(tenant=recipe.tenant, pk__in=kind_ids):
                kind_uitkomst[kind_recept.pk] = bouw_snapshot(kind_recept)
            raise _Terugdraaien
    except _Terugdraaien:
        pass
    return uitkomst, kind_uitkomst


def _bewaar_kindproeven(
    proef: RecipeVersion,
    snapshots: dict[int, dict[str, Any]],
    keuzes: dict[int, str],
    actor: Any,
) -> None:
    """Maak of werk de kindproeven bij; een ongewijzigd subrecept heeft geen kindproef nodig."""
    from recipes.services.recept_subrecept import actieve_kindproeven

    bestaande = {k.recipe_id: k for k in actieve_kindproeven(proef)}
    gekoppeld = {k["child_recipe_id"] for k in proef.snapshot.get("koppelingen", [])}
    for child in Recipe.objects.filter(tenant=proef.tenant, pk__in=list(snapshots)):
        kind = bestaande.get(child.pk)
        # Uit het hoofdrecept gehaald, of terug op de stand waarop hij bouwde: geen kindproef
        # meer (anders zou "eigen" toch een kopie maken, of "alle" toch de rest raken).
        basis_snapshot = kind.basis.snapshot if kind is not None and kind.basis else None
        if kind is not None and (
            child.pk not in gekoppeld
            or (
                basis_snapshot is not None
                and not vergelijk_snapshots(basis_snapshot, snapshots[child.pk])
            )
        ):
            kind.status = RecipeVersionStatus.WEGGEGOOID
            kind.save(update_fields=["status", "bijgewerkt"])
            continue
        if child.pk not in gekoppeld:
            continue
        snapshot = snapshots[child.pk]
        if kind is None:
            vergrendel(child)
            basis = leg_live_vast(child, actor=actor)
            if not vergelijk_snapshots(basis.snapshot, snapshot):
                continue
            kind = RecipeVersion.objects.create(
                tenant=proef.tenant,
                recipe=child,
                nummer=_volgend_nummer(child),
                status=RecipeVersionStatus.PROEF,
                naam=f"{proef.naam} ({proef.recipe.name})"[:80],
                basis=basis,
                snapshot=snapshot,
                hoort_bij=proef,
                gemaakt_door=actor if getattr(actor, "is_authenticated", False) else None,
            )
        elif kind.snapshot != snapshot:
            tussen = list(kind.tussenstanden) + [
                {"opgeslagen": kind.bijgewerkt.isoformat(), "snapshot": kind.snapshot}
            ]
            kind.tussenstanden = tussen[-MAX_TUSSENSTANDEN:]
            kind.snapshot = snapshot
        if child.pk in keuzes:
            kind.subrecept_keuze = keuzes[child.pk]
        kind.wijzigingen = vergelijk_snapshots(kind.basis.snapshot, snapshot) if kind.basis else []
        kind.save()


def bewaar_proef(
    proef: RecipeVersion,
    structuur: dict[str, Any],
    productie: dict[str, Any] | None = None,
    *,
    producten: list[dict[str, Any]] | None = None,
    geladen_bijgewerkt: datetime | None = None,
    subrecept_keuzes: dict[int, str] | None = None,
    getypt: list[dict[str, Any]] | None = None,
    kop: dict[str, Any] | None = None,
    actor: Any = None,
    request: Any = None,
) -> RecipeVersion:
    """Sla een stand van de proef op; de vorige stand gaat naar de tussenstanden.

    ``kop`` (O1, ``recept_kop``): naam, categorie, bereiding, voorraad en uitgang naast *getypt*.

    ``getypt`` (R9c): de getypte wijzigingen van het scherm op de stand van de proef
    (``proef_getypt``) in plaats van de oude invoer *structuur*/*productie*.

    Wijzigt de invoer een subrecept dat ook door andere recepten wordt gebruikt, dan moet
    ``subrecept_keuzes`` per subrecept ``alle`` of ``eigen`` geven (anders SubreceptKeuzeNodig).

    ``geladen_bijgewerkt``: de ``bijgewerkt`` die het scherm bij het laden kreeg. Is de proef
    intussen elders opgeslagen, dan weigert dit (ProefVerouderd) in plaats van te overschrijven.

    ``producten``: stuks per batch en gewicht per stuk per product, zoals de bakker ze in de
    proef typte. Ze gaan mee in de snapshot en worden pas live bij in gebruik nemen.
    """
    origineel = proef
    with transaction.atomic():
        proef = _herlaad_proef(
            proef, (RecipeVersionStatus.PROEF,), _("Alleen een proef kan worden opgeslagen.")
        )
        if geladen_bijgewerkt is not None and geladen_bijgewerkt < proef.bijgewerkt:
            raise ProefVerouderd(_("Deze proef is intussen gewijzigd - herlaad de pagina"))
        from recipes.services.recept_subrecept import bepaal_keuzes

        gewijzigd = [int(c["recipe_id"]) for c in structuur.get("modified_child_recipes") or []]
        if getypt is not None:
            from recipes.services.recept_getypt import kinderen_van

            gewijzigd = kinderen_van(getypt)
        from recipes.services.recept_subrecept import actieve_kindproeven

        # Een eerder gemaakte keuze geldt door; het scherm hoeft hem niet elke opslag te sturen.
        eerder = {
            k.recipe_id: k.subrecept_keuze for k in actieve_kindproeven(proef) if k.subrecept_keuze
        }
        keuzes = bepaal_keuzes(proef.recipe, gewijzigd, eerder | (subrecept_keuzes or {}))
        snapshot, kind_snapshots = _proefopslag(
            proef, structuur, productie or {}, producten, getypt, kop
        )
        if proef.snapshot and proef.snapshot != snapshot:
            tussen = list(proef.tussenstanden) + [
                {"opgeslagen": proef.bijgewerkt.isoformat(), "snapshot": proef.snapshot}
            ]
            proef.tussenstanden = tussen[-MAX_TUSSENSTANDEN:]
        proef.snapshot = snapshot
        proef.save(update_fields=["snapshot", "tussenstanden", "bijgewerkt"])
        _bewaar_kindproeven(proef, kind_snapshots, keuzes, actor)
        proef.wijzigingen = _wijzigingen(proef)
        proef.save(update_fields=["wijzigingen"])
        log_activity(
            tenant=proef.tenant,
            actor=actor,
            action="recipe_trial_saved",
            target_type="recipe",
            target_id=proef.recipe_id,
            target_label=f"{proef.recipe.name}: {proef.naam}"[:200],
            changes={"wijzigingen": len(proef.wijzigingen)},
            request=request,
        )
    origineel.refresh_from_db()
    return origineel


def gooi_proef_weg(
    proef: RecipeVersion, *, actor: Any = None, request: Any = None
) -> RecipeVersion:
    """Zet een proef (of geplande versie) op weggegooid; nooit hard verwijderen."""
    origineel = proef
    with transaction.atomic():
        proef = _herlaad_proef(
            proef,
            (RecipeVersionStatus.PROEF, RecipeVersionStatus.GEPLAND),
            _("Alleen een proef kan worden weggegooid."),
        )
        proef.status = RecipeVersionStatus.WEGGEGOOID
        proef.ingangsdatum = None
        proef.save(update_fields=["status", "ingangsdatum", "bijgewerkt"])
        proef.kindproeven.exclude(status=RecipeVersionStatus.WEGGEGOOID).update(
            status=RecipeVersionStatus.WEGGEGOOID, ingangsdatum=None
        )
        log_activity(
            tenant=proef.tenant,
            actor=actor,
            action="recipe_trial_discarded",
            target_type="recipe",
            target_id=proef.recipe_id,
            target_label=f"{proef.recipe.name}: {proef.naam}"[:200],
            request=request,
        )
    origineel.refresh_from_db()
    return origineel


def _naam_van(gebruiker: Any) -> str:
    """Voornaam, anders gebruikersnaam; leeg zonder gebruiker (cron, beheer)."""
    if gebruiker is None:
        return ""
    return str(getattr(gebruiker, "first_name", "") or getattr(gebruiker, "username", ""))


def versies_overzicht(recipe: Recipe) -> list[dict[str, Any]]:
    """De versielijst van *recipe* zonder snapshots (nieuwste eerst, weggegooid niet).

    Leest alleen. Heeft het recept nog geen versie, dan is de lijst leeg; de eerste proef maakt
    v1 aan.
    """
    # audit: geen gebruikersactie - alleen lezen
    from recipes.services.recept_versie_bakken import gebakken_per_versie

    versies = recipe.versions.exclude(status=RecipeVersionStatus.WEGGEGOOID).order_by("-nummer")
    gebakken = gebakken_per_versie(recipe)
    return [
        {
            "id": v.pk,
            "nummer": v.nummer,
            "status": v.status,
            "naam": v.naam,
            "basis_nummer": v.basis.nummer if v.basis_id and v.basis else None,
            # Kindproef: hoort bij de proef van een hoofdrecept en is alleen daar te wijzigen.
            "hoort_bij": (
                {
                    "id": v.hoort_bij_id,
                    "recept_id": v.hoort_bij.recipe_id,
                    "recept": v.hoort_bij.recipe.name,
                }
                if v.hoort_bij_id and v.hoort_bij
                else None
            ),
            "subrecept_keuze": v.subrecept_keuze,
            "wijzigingen": v.wijzigingen,
            "tussenstanden": len(v.tussenstanden),
            "ingangsdatum": v.ingangsdatum.isoformat() if v.ingangsdatum else None,
            "in_gebruik_van": v.in_gebruik_van.isoformat() if v.in_gebruik_van else None,
            "in_gebruik_tot": v.in_gebruik_tot.isoformat() if v.in_gebruik_tot else None,
            "aangemaakt": v.aangemaakt.isoformat(),
            "bijgewerkt": v.bijgewerkt.isoformat(),
            "door": _naam_van(v.gemaakt_door),
            # Herleidbaarheid (B12): bakdagen en stuks binnen het venster van deze versie.
            "gebakken": gebakken.get(v.pk),
        }
        for v in versies.select_related("basis", "hoort_bij__recipe", "gemaakt_door")
    ]
