"""Review/controle-endpoints voor de pakbon-wachtrij (tenant-scoped).

De bakker kijkt concept-leveringen na: koppelt onzekere regels (leert meteen een alias
voor de volgende keer) en bevestigt de levering ("klopt dit? ja"). ADR-0002: bind aan
de serializer; tenant-scoped op ``request.tenant`` met bakker-rol.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST
from django_ratelimit.decorators import ratelimit

from core.mixins import role_required
from core.models import TenantStaff
from core.services.activity_log import build_changes, log_activity
from recipes.models import Ingredient
from recipes.services.recipe_import.units import to_grams
from sourcing.forms import LeveringBevestigForm
from sourcing.models import Levering, Leveringsregel, LeveringStatus, RegelSoort
from sourcing.serializers import (
    NieuwIngredientSerializer,
    RegelBioSerializer,
    RegelCorrectieSerializer,
    RegelInhoudSerializer,
    RegelKloptSerializer,
    RegelKoppelSerializer,
    RegelSoortSerializer,
    VoorraadtellingenBulkSerializer,
    VoorraadtellingSerializer,
)
from sourcing.services.bon_aanbieden import kick_parse_pakbon
from sourcing.services.levering_acties import annuleer_levering, start_herlees_levering
from sourcing.services.levering_bevestigen import (
    BevestigFout,
    bevestig_levering,
    vragen_bij_levering,
)
from sourcing.services.levering_intake import besteldatum_hint
from sourcing.services.leveringen_overzicht import leveringen_voor_overzicht
from sourcing.services.leveringsregel_edit import (
    corrigeer_regel,
    learn_inhoud,
    regel_klopt,
    set_regel_bio,
    set_regel_inhoud,
    set_regel_soort,
    veld_snapshot,
    verwijder_regel,
)
from sourcing.services.match import (
    learn_alias,
    prijs_hints_voor_regels,
    suggesties_voor_regels,
)
from sourcing.services.nieuw_ingredient import maak_en_koppel_ingredient
from sourcing.services.voorraad import record_voorraadtelling

# Welke regelvelden elk correctie-endpoint kan raken. De voor/na-waarden hiervan gaan mee in
# de audit-log (``changes``), zodat de foutmaat per veld meetbaar is zonder handwerk: wat las
# het model, en wat maakte de bakker ervan.
_VELDEN_KOPPEL = ("ingredient",)
_VELDEN_KLOPT = (
    "ingredient",
    "is_organic",
    "inhoud_per_stuk",
    "inhoud_eenheid",
    "netto_gewicht_g",
)
_VELDEN_INHOUD = (
    "stuks_per_colli",
    "inhoud_per_stuk",
    "inhoud_eenheid",
    "inkoopprijs",
    "prijs_soort",
    "prijs_incl_btw",
    "netto_gewicht_g",
)
_VELDEN_BIO = ("is_organic",)
_VELDEN_SOORT = ("regel_soort", "controle_status")
_VELDEN_CORRECTIE = ("ruwe_naam", "hoeveelheid", "eenheid", "netto_gewicht_g")


def _first_error(errors: dict[str, Any]) -> str:
    for msgs in errors.values():
        if isinstance(msgs, list) and msgs:
            return str(msgs[0])
    return _("Ongeldige invoer")


def _format_hoeveelheid(value: Decimal | None) -> str | None:
    """Pakbon-hoeveelheid leesbaar voor de bakker.

    Het veld bewaart met 3 decimalen, dus een heel getal komt eruit als ``25.000`` -
    in het Nederlands leest dat als 25000 (punt = duizendtal). Strip daarom de
    trailing nullen en gebruik de NL-decimaalkomma: ``25.000`` -> ``25``,
    ``25.500`` -> ``25,5``.
    """
    if value is None:
        return None
    return format(value.normalize(), "f").replace(".", ",")


def _get_regel_for_tenant(tenant: Any, *, levering_id: int, regel_id: int) -> Leveringsregel | None:
    return (
        Leveringsregel.objects.select_related("levering")
        .filter(pk=regel_id, levering_id=levering_id, levering__tenant=tenant)
        .first()
    )


def _regel_dict(
    regel: Leveringsregel,
    suggestie: Ingredient | None = None,
    prijs_hint: tuple[Decimal, Decimal] | None = None,
) -> dict[str, Any]:
    ingredient = regel.ingredient if regel.ingredient_id is not None else None
    afwijking, vorige_prijs = prijs_hint if prijs_hint is not None else (None, None)
    return {
        "id": regel.pk,
        "ruwe_naam": regel.ruwe_naam,
        "hoeveelheid": _format_hoeveelheid(regel.hoeveelheid),
        "eenheid": regel.eenheid,
        "is_organic": regel.is_organic,
        "ingredient_id": regel.ingredient_id,
        "ingredient_naam": ingredient.name if ingredient is not None else None,
        "gekoppeld": regel.ingredient_id is not None,
        # Zwakke suggestie (naam-exact, nog niet gekoppeld): tonen, niet automatisch koppelen.
        "suggestie_ingredient_id": suggestie.pk if suggestie is not None else None,
        "suggestie_naam": suggestie.name if suggestie is not None else None,
        # Inhoud-per-stuk + prijs + bevestigd netto (de reken-rij; C6 toont ze).
        "stuks_per_colli": _format_hoeveelheid(regel.stuks_per_colli),
        "inhoud_per_stuk": _format_hoeveelheid(regel.inhoud_per_stuk),
        "inhoud_eenheid": regel.inhoud_eenheid,
        "bedrag": str(regel.bedrag) if regel.bedrag is not None else None,
        "regel_soort": regel.regel_soort,
        # Prijsgeheugen: alleen gevuld als de prijs meer dan de drempel afwijkt van de
        # vorige keer bij dezelfde leverancier (een hint, nooit een blokkade).
        "prijs_afwijking_pct": (
            str((afwijking * 100).quantize(Decimal("0.1"))) if afwijking is not None else None
        ),
        "vorige_prijs": str(vorige_prijs) if vorige_prijs is not None else None,
        # Uitkomst van de rekencontrole (velden, geen rekenwerk per request; 10c toont ze).
        "controle_status": regel.controle_status,
        "netto_suggestie_g": (
            str(regel.netto_suggestie_g) if regel.netto_suggestie_g is not None else None
        ),
        # Is de pakbon-eenheid zelf al massa (kg/g)? Dan telt 'ie direct mee via to_grams en
        # hoeft de bakker geen inhoud-per-stuk in te vullen (read-only-rij). 1 bron = to_grams.
        "eenheid_is_massa": bool(regel.eenheid)
        and to_grams(Decimal("1"), regel.eenheid).grams is not None,
        "netto_gewicht_g": (
            str(regel.netto_gewicht_g) if regel.netto_gewicht_g is not None else None
        ),
        "inkoopprijs": str(regel.inkoopprijs) if regel.inkoopprijs is not None else None,
        "prijs_soort": regel.prijs_soort,
        "prijs_incl_btw": regel.prijs_incl_btw,
        # De server bezit de URL-structuur; de frontend hoeft geen paden te bouwen.
        "koppel_url": reverse("sourcing:pakbon_regel_koppel", args=[regel.levering_id, regel.pk]),
        "nieuw_ingredient_url": reverse(
            "sourcing:pakbon_regel_nieuw_ingredient", args=[regel.levering_id, regel.pk]
        ),
        "klopt_url": reverse("sourcing:pakbon_regel_klopt", args=[regel.levering_id, regel.pk]),
        "inhoud_url": reverse("sourcing:pakbon_regel_inhoud", args=[regel.levering_id, regel.pk]),
        "bio_url": reverse("sourcing:pakbon_regel_bio", args=[regel.levering_id, regel.pk]),
        "correctie_url": reverse(
            "sourcing:pakbon_regel_correctie", args=[regel.levering_id, regel.pk]
        ),
        "soort_url": reverse("sourcing:pakbon_regel_soort", args=[regel.levering_id, regel.pk]),
        "verwijder_url": reverse(
            "sourcing:pakbon_regel_verwijder", args=[regel.levering_id, regel.pk]
        ),
    }


def _levering_dict(levering: Levering) -> dict[str, Any]:
    supplier = levering.supplier
    suggesties = suggesties_voor_regels(levering)
    prijs_hints = prijs_hints_voor_regels(levering)
    return {
        "id": levering.pk,
        "leveringsdatum": levering.leveringsdatum.isoformat(),
        "leverancier": supplier.name if supplier is not None else None,
        "regels": [
            _regel_dict(r, suggesties.get(r.pk), prijs_hints.get(r.pk))
            for r in levering.regels.all()
        ],
        "controle_status": levering.controle_status,
        "controle_groen": levering.controle_groen,
        "controle_rood": levering.controle_rood,
        "controle_verschil": (
            str(levering.controle_verschil) if levering.controle_verschil is not None else None
        ),
        "totaalbedrag": str(levering.totaalbedrag) if levering.totaalbedrag is not None else None,
        "besteldatum_hint": _iso(besteldatum_hint(levering)),
        # Alleen onlogische prijzen en gewichten; leeg = alles loopt vanzelf door.
        "vragen": [
            v.als_dict() for v in vragen_bij_levering(levering, list(levering.regels.all()))
        ],
        "bevestig_url": reverse("sourcing:pakbon_bevestig", args=[levering.pk]),
    }


def _iso(dag: date | None) -> str | None:
    return dag.isoformat() if dag else None


def _open_taken(levering: Levering) -> int:
    """Hoeveel regels wachten nog op de bakker? Kosten en emballage vragen geen koppeling."""
    return sum(
        1
        for regel in levering.regels.all()
        if regel.ingredient_id is None and regel.regel_soort == RegelSoort.PRODUCT
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_GET
def pakbon_wachtrij_page(request: HttpRequest) -> HttpResponse:
    """Het controlescherm (Alpine-app die de wachtrij/koppel/bevestig-API gebruikt)."""
    return render(request, "sourcing/pakbon_wachtrij.html", {"active_page": "leveringen"})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_GET
def pakbon_leveringen_page(request: HttpRequest) -> HttpResponse:
    """Overzicht van recente pakbon-leveringen, ook bevestigd of mislukt."""
    tenant = request.tenant  # type: ignore[attr-defined]
    leveringen = leveringen_voor_overzicht(tenant)
    rows = [
        {
            "levering": levering,
            "regel_count": len(levering.regels.all()),
            "open_taken": _open_taken(levering),
        }
        for levering in leveringen
    ]
    return render(
        request,
        "sourcing/pakbon_leveringen.html",
        {
            "active_page": "leveringen",
            "rows": rows,
        },
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_GET
def pakbon_wachtrij(request: HttpRequest) -> JsonResponse:
    """De controle-wachtrij: concept-leveringen die nog bevestigd moeten worden."""
    tenant = request.tenant  # type: ignore[attr-defined]
    leveringen = (
        Levering.objects.for_tenant(tenant)
        .filter(status=LeveringStatus.CONCEPT)
        .select_related("supplier")
        .prefetch_related("regels__ingredient")
        .order_by("-leveringsdatum", "-created_at")
    )
    return JsonResponse({"leveringen": [_levering_dict(item) for item in leveringen]})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def pakbon_regel_koppel(request: HttpRequest, levering_id: int, regel_id: int) -> JsonResponse:
    """Koppel een pakbonregel aan een ingredient + leer de alias voor de volgende keer."""
    tenant = request.tenant  # type: ignore[attr-defined]
    regel = _get_regel_for_tenant(tenant, levering_id=levering_id, regel_id=regel_id)
    if regel is None:
        return JsonResponse({"error": _("Regel niet gevonden.")}, status=404)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    serializer = RegelKoppelSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    ingredient = Ingredient.objects.filter(
        pk=serializer.validated_data["ingredient_id"], tenant=tenant, is_active=True
    ).first()
    if ingredient is None:
        return JsonResponse({"error": _("Onbekend ingredient.")}, status=400)

    voor = veld_snapshot(regel, _VELDEN_KOPPEL)
    regel.ingredient = ingredient
    regel.save(update_fields=["ingredient"])
    learn_alias(regel)
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="pakbonregel_gekoppeld",
        target_type="leveringsregel",
        target_id=regel.pk,
        target_label=regel.ruwe_naam,
        changes=build_changes(voor, veld_snapshot(regel, _VELDEN_KOPPEL)),
        request=request,
    )
    return JsonResponse({"regel_id": regel.pk, "ingredient_id": ingredient.pk})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def pakbon_regel_klopt(request: HttpRequest, levering_id: int, regel_id: int) -> JsonResponse:
    """'Regel klopt': bevestig ingredient + bio + inhoud in één keer en leer alles samen."""
    tenant = request.tenant  # type: ignore[attr-defined]
    regel = _get_regel_for_tenant(tenant, levering_id=levering_id, regel_id=regel_id)
    if regel is None:
        return JsonResponse({"error": _("Regel niet gevonden.")}, status=404)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    serializer = RegelKloptSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    ingredient = Ingredient.objects.filter(
        pk=serializer.validated_data["ingredient_id"], tenant=tenant, is_active=True
    ).first()
    if ingredient is None:
        return JsonResponse({"error": _("Onbekend ingredient.")}, status=400)

    voor = veld_snapshot(regel, _VELDEN_KLOPT)
    try:
        regel_klopt(
            regel,
            ingredient=ingredient,
            is_organic=serializer.validated_data["is_organic"],
            inhoud_per_stuk=serializer.validated_data["inhoud_per_stuk"],
            inhoud_eenheid=serializer.validated_data["inhoud_eenheid"],
        )
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    log_activity(
        tenant=tenant,
        actor=request.user,
        action="pakbonregel_bevestigd",
        target_type="leveringsregel",
        target_id=regel.pk,
        target_label=regel.ruwe_naam,
        changes=build_changes(voor, veld_snapshot(regel, _VELDEN_KLOPT)),
        request=request,
    )
    return JsonResponse(_regel_dict(regel))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def pakbon_regel_nieuw_ingredient(
    request: HttpRequest, levering_id: int, regel_id: int
) -> JsonResponse:
    """Maak een nieuw ingredient vanuit de review en koppel het aan deze regel."""
    tenant = request.tenant  # type: ignore[attr-defined]
    regel = _get_regel_for_tenant(tenant, levering_id=levering_id, regel_id=regel_id)
    if regel is None:
        return JsonResponse({"error": _("Regel niet gevonden.")}, status=404)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    serializer = NieuwIngredientSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    naam = serializer.validated_data["naam"].strip()
    # Kijk ook naar gearchiveerde namen: de unique-constraint is (tenant, name) en telt die mee.
    # Zonder deze tak glipt een gearchiveerde naamgenoot langs de poort en koppelt de service de
    # regel stil aan dat oude record, met het bio-vinkje en het stuksgewicht in de prullenbak.
    bestaand = Ingredient.objects.filter(tenant=tenant, name__iexact=naam).first()
    if bestaand is not None and bestaand.is_active:
        # Duplicaat: niet stilletjes een tweede maken; toon het bestaande als suggestie.
        return JsonResponse(
            {
                "error": _("'%(naam)s' bestaat al - koppel dit bestaande ingredient.")
                % {"naam": bestaand.name},
                "suggestie_ingredient_id": bestaand.pk,
                "suggestie_naam": bestaand.name,
            },
            status=400,
        )
    if bestaand is not None:
        # Bewust geen "herstel het in de kennisbank": een gearchiveerd ingredient is daar niet
        # terug te zetten en niet te hernoemen (ingredient_update_api filtert op is_active).
        # Een andere naam kiezen is de enige uitweg die de bakker echt heeft.
        return JsonResponse(
            {
                "error": _(
                    "'%(naam)s' bestaat al, maar is gearchiveerd. "
                    "Kies een andere naam voor dit ingredient."
                )
                % {"naam": bestaand.name},
            },
            status=400,
        )

    try:
        ingredient = maak_en_koppel_ingredient(
            regel,
            naam=naam,
            is_organic=serializer.validated_data["is_organic"],
            gewicht_per_stuk_g=serializer.validated_data["gewicht_per_stuk_g"],
        )
    except ValueError as exc:
        # Fail-closed vangnet (de buitendeur ving dit al af; defense in depth, ADR-0002).
        # Bereikbaar bij twee gelijktijdige verzoeken: de poort ziet nog niets, de service wel.
        return JsonResponse({"error": str(exc)}, status=400)
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="ingredient_aangemaakt_review",
        target_type="ingredient",
        target_id=ingredient.pk,
        target_label=ingredient.name,
        request=request,
    )
    return JsonResponse(_regel_dict(regel))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def pakbon_regel_inhoud(request: HttpRequest, levering_id: int, regel_id: int) -> JsonResponse:
    """Sla inhoud-per-stuk + prijs op een regel op -> herbereken netto + leer de inhoud."""
    tenant = request.tenant  # type: ignore[attr-defined]
    regel = _get_regel_for_tenant(tenant, levering_id=levering_id, regel_id=regel_id)
    if regel is None:
        return JsonResponse({"error": _("Regel niet gevonden.")}, status=404)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    serializer = RegelInhoudSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    voor = veld_snapshot(regel, _VELDEN_INHOUD)
    try:
        set_regel_inhoud(
            regel,
            inhoud_per_stuk=serializer.validated_data.get("inhoud_per_stuk"),
            inhoud_eenheid=serializer.validated_data["inhoud_eenheid"],
            inkoopprijs=serializer.validated_data.get("inkoopprijs"),
            prijs_soort=serializer.validated_data["prijs_soort"],
            prijs_incl_btw=serializer.validated_data["prijs_incl_btw"],
            stuks_per_colli=serializer.validated_data.get("stuks_per_colli"),
        )
    except ValueError as exc:
        # Fail-closed vangnet (de buitendeur ving dit al af; defense in depth, ADR-0002).
        return JsonResponse({"error": str(exc)}, status=400)

    learn_inhoud(regel)
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="pakbonregel_inhoud_gewijzigd",
        target_type="leveringsregel",
        target_id=regel.pk,
        target_label=regel.ruwe_naam,
        changes=build_changes(voor, veld_snapshot(regel, _VELDEN_INHOUD)),
        request=request,
    )
    return JsonResponse(_regel_dict(regel))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def pakbon_regel_bio(request: HttpRequest, levering_id: int, regel_id: int) -> JsonResponse:
    """Zet de bio-status van een regel aan/uit (bv. Demeter) -> leer 't op de alias."""
    tenant = request.tenant  # type: ignore[attr-defined]
    regel = _get_regel_for_tenant(tenant, levering_id=levering_id, regel_id=regel_id)
    if regel is None:
        return JsonResponse({"error": _("Regel niet gevonden.")}, status=404)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    serializer = RegelBioSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    voor = veld_snapshot(regel, _VELDEN_BIO)
    set_regel_bio(regel, is_organic=serializer.validated_data["is_organic"])
    learn_inhoud(regel)
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="pakbonregel_bio_gewijzigd",
        target_type="leveringsregel",
        target_id=regel.pk,
        target_label=regel.ruwe_naam,
        changes=build_changes(voor, veld_snapshot(regel, _VELDEN_BIO)),
        request=request,
    )
    return JsonResponse(_regel_dict(regel))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def pakbon_regel_soort(request: HttpRequest, levering_id: int, regel_id: int) -> JsonResponse:
    """Markeer een regel als kostenregel, emballage, niet-geleverd of juist weer product."""
    tenant = request.tenant  # type: ignore[attr-defined]
    regel = _get_regel_for_tenant(tenant, levering_id=levering_id, regel_id=regel_id)
    if regel is None:
        return JsonResponse({"error": _("Regel niet gevonden.")}, status=404)
    if regel.levering.status != LeveringStatus.CONCEPT:
        return JsonResponse(
            {"error": _("Alleen concept-leveringen kunnen worden aangepast.")}, status=400
        )

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    serializer = RegelSoortSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    voor = veld_snapshot(regel, _VELDEN_SOORT)
    try:
        set_regel_soort(regel, regel_soort=serializer.validated_data["regel_soort"])
    except ValueError as exc:
        # Fail-closed vangnet (de buitendeur ving dit al af; defense in depth, ADR-0002).
        return JsonResponse({"error": str(exc)}, status=400)

    log_activity(
        tenant=tenant,
        actor=request.user,
        action="pakbonregel_soort_gewijzigd",
        target_type="leveringsregel",
        target_id=regel.pk,
        target_label=regel.ruwe_naam,
        changes=build_changes(voor, veld_snapshot(regel, _VELDEN_SOORT)),
        request=request,
    )
    return JsonResponse(_regel_dict(regel))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def pakbon_regel_correctie(request: HttpRequest, levering_id: int, regel_id: int) -> JsonResponse:
    """Corrigeer een fout gelezen naam/aantal/eenheid op een pakbonregel."""
    tenant = request.tenant  # type: ignore[attr-defined]
    regel = _get_regel_for_tenant(tenant, levering_id=levering_id, regel_id=regel_id)
    if regel is None:
        return JsonResponse({"error": _("Regel niet gevonden.")}, status=404)
    if regel.levering.status != LeveringStatus.CONCEPT:
        return JsonResponse(
            {"error": _("Alleen concept-leveringen kunnen worden aangepast.")}, status=400
        )

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    serializer = RegelCorrectieSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    voor = veld_snapshot(regel, _VELDEN_CORRECTIE)
    try:
        corrigeer_regel(
            regel,
            ruwe_naam=serializer.validated_data["ruwe_naam"],
            hoeveelheid=serializer.validated_data.get("hoeveelheid"),
            eenheid=serializer.validated_data["eenheid"],
        )
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    log_activity(
        tenant=tenant,
        actor=request.user,
        action="pakbonregel_gecorrigeerd",
        target_type="leveringsregel",
        target_id=regel.pk,
        target_label=regel.ruwe_naam,
        changes=build_changes(voor, veld_snapshot(regel, _VELDEN_CORRECTIE)),
        request=request,
    )
    return JsonResponse(_regel_dict(regel))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def pakbon_regel_verwijder(request: HttpRequest, levering_id: int, regel_id: int) -> JsonResponse:
    """Verwijder een fout of dubbel gelezen pakbonregel uit een concept-levering."""
    tenant = request.tenant  # type: ignore[attr-defined]
    regel = _get_regel_for_tenant(tenant, levering_id=levering_id, regel_id=regel_id)
    if regel is None:
        return JsonResponse({"error": _("Regel niet gevonden.")}, status=404)
    if regel.levering.status != LeveringStatus.CONCEPT:
        return JsonResponse(
            {"error": _("Alleen concept-leveringen kunnen worden aangepast.")}, status=400
        )

    target_label = regel.ruwe_naam
    verwijder_regel(regel)
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="pakbonregel_verwijderd",
        target_type="leveringsregel",
        target_id=regel_id,
        target_label=target_label,
        request=request,
    )
    return JsonResponse({"regel_id": regel_id, "deleted": True})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def pakbon_bevestig(request: HttpRequest, levering_id: int) -> JsonResponse:
    """Bevestig een levering ('klopt dit? ja') via ``bevestig_levering`` (grenzen 1-3).

    409 met ``redenen`` als een grens geraakt is; ``toch_mogelijk`` zegt of de bakker met een
    reden (POST-velden ``toch`` en ``reden``) alsnog kan bevestigen.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    levering = (
        Levering.objects.for_tenant(tenant).select_related("tenant").filter(pk=levering_id).first()
    )
    if levering is None:
        return JsonResponse({"error": _("Levering niet gevonden.")}, status=404)
    form = LeveringBevestigForm(request.POST)
    if not form.is_valid():
        return JsonResponse(
            {"error": " ".join(str(e) for e in form.non_field_errors()) or "Ongeldig."}, status=400
        )

    try:
        bevestig_levering(
            levering,
            actor=request.user,
            toch=form.cleaned_data["toch"],
            reden=form.cleaned_data["reden"],
            antwoorden=form.cleaned_data["antwoorden"],
            request=request,
        )
    except BevestigFout as exc:
        return JsonResponse(
            {
                "error": "Deze levering kan zo niet bevestigd worden.",
                "redenen": exc.redenen,
                "toch_mogelijk": exc.toch_mogelijk,
                "vragen": [vraag.als_dict() for vraag in exc.vragen],
            },
            status=409,
        )
    return JsonResponse({"id": levering.pk, "status": levering.status})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def pakbon_annuleren(request: HttpRequest, levering_id: int) -> JsonResponse:
    """Annuleer een niet-bevestigde levering (verkeerde of mislukte scan wegzetten)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    levering = Levering.objects.for_tenant(tenant).filter(pk=levering_id).first()
    if levering is None:
        return JsonResponse({"error": _("Levering niet gevonden.")}, status=404)
    try:
        annuleer_levering(levering)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    log_activity(
        tenant=tenant,
        actor=request.user,
        action="levering_geannuleerd",
        target_type="levering",
        target_id=levering.pk,
        target_label=f"Levering {levering.pk}",
        request=request,
    )
    return JsonResponse({"id": levering.pk, "status": levering.status})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def pakbon_herlezen(request: HttpRequest, levering_id: int) -> JsonResponse:
    """Laat dezelfde pakbon-foto opnieuw door de lees-worker halen."""
    tenant = request.tenant  # type: ignore[attr-defined]
    levering = Levering.objects.for_tenant(tenant).filter(pk=levering_id).first()
    if levering is None:
        return JsonResponse({"error": _("Levering niet gevonden.")}, status=404)
    try:
        start_herlees_levering(levering)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    kick_parse_pakbon(levering.pk)
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="levering_opnieuw_gelezen",
        target_type="levering",
        target_id=levering.pk,
        target_label=f"Levering {levering.pk}",
        request=request,
    )
    return JsonResponse({"id": levering.pk, "status": levering.status})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def voorraad_telling_invoeren(request: HttpRequest) -> JsonResponse:
    """Leg een getelde voorraad vast ('Voorraad invoeren') - het massabalans-ijkpunt."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    serializer = VoorraadtellingSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    ingredient = Ingredient.objects.filter(
        pk=serializer.validated_data["ingredient_id"], tenant=tenant, is_active=True
    ).first()
    if ingredient is None:
        return JsonResponse({"error": _("Onbekend ingredient.")}, status=400)

    telling = record_voorraadtelling(
        tenant=tenant,
        ingredient=ingredient,
        hoeveelheid=serializer.validated_data["hoeveelheid"],
        eenheid=serializer.validated_data["eenheid"],
        reden=serializer.validated_data["reden"],
        teldatum=serializer.validated_data["teldatum"],
    )
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="voorraadtelling_ingevoerd",
        target_type="voorraadtelling",
        target_id=telling.pk,
        target_label=ingredient.name,
        request=request,
    )
    return JsonResponse(
        {
            "id": telling.pk,
            "ingredient_id": ingredient.pk,
            "getelde_hoeveelheid_g": str(telling.getelde_hoeveelheid),
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def voorraad_tellingen_bulk_invoeren(request: HttpRequest) -> JsonResponse:
    """Leg meerdere getelde voorraden in een keer vast voor de telstaat."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    serializer = VoorraadtellingenBulkSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    regels = serializer.validated_data["regels"]
    ingredient_ids = {regel["ingredient_id"] for regel in regels}
    ingredients = Ingredient.objects.filter(
        pk__in=ingredient_ids, tenant=tenant, is_active=True
    ).in_bulk()
    if len(ingredients) != len(ingredient_ids):
        return JsonResponse({"error": _("Onbekend ingredient.")}, status=400)

    tellingen = []
    try:
        with transaction.atomic():
            for regel in regels:
                ingredient = ingredients[regel["ingredient_id"]]
                telling = record_voorraadtelling(
                    tenant=tenant,
                    ingredient=ingredient,
                    hoeveelheid=regel["hoeveelheid"],
                    eenheid=regel["eenheid"],
                    reden=regel["reden"],
                    teldatum=serializer.validated_data["teldatum"],
                )
                tellingen.append(telling)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    log_activity(
        tenant=tenant,
        actor=request.user,
        action="voorraadtellingen_bulk_ingevoerd",
        target_type="voorraadtelling",
        target_id=tellingen[0].pk,
        target_label=f"{len(tellingen)} voorraadtellingen",
        request=request,
    )
    return JsonResponse(
        {
            "count": len(tellingen),
            "ids": [telling.pk for telling in tellingen],
        }
    )
