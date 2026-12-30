"""Read-only massabalans-scherm (sourcing C8c).

Een dunne view (alleen HTTP/render): de berekening leeft in ``compute_massabalans``
(service), de periode-keuze in ``MassabalansPeriodeForm`` (buitendeur). Hier vertalen
we elke ``MassabalansRegel`` naar een display-dict - grammen naar leesbare kg met
NL-komma, en de ``drift_status`` naar een badge (css-class + label + hover-tooltip),
precies de mockup ``docs/mockups/skal_massabalans_2026-06-15.html``. Geen business-
logica, geen mutaties: de tel-actie loopt via het bestaande C8b-endpoint.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format, get_format
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET, require_POST
from django_ratelimit.decorators import ratelimit

from core.mixins import role_required, schakelaar_vereist
from core.models import TenantStaff
from core.services.activity_log import log_activity
from sourcing.forms import MassabalansPeriodeForm
from sourcing.models import MassabalansArchief
from sourcing.pdf.massabalans_pdf import build_massabalans_pdf
from sourcing.serializers import MassabalansArchiveerSerializer
from sourcing.services.massabalans import (
    DRIFT_MARGE_PCT,
    DriftStatus,
    MassabalansRegel,
    compute_massabalans,
)
from sourcing.services.massabalans_archief import archiveer_massabalans
from sourcing.services.massabalans_export import build_massabalans_csv
from sourcing.services.massabalans_periode import periode_bereik, periode_label, periode_titel
from sourcing.services.versiefouten import verzamel_versiefouten
from sourcing.views import _first_error

# Per drift-status: (css-class, hover-tooltip). De badge-tekst komt uit _BADGE_LABEL
# (de export houdt ``DRIFT_STATUS_LABEL``); de tooltip legt de status uit (mockup: .badge-tip).
_BADGE_STYLE: dict[str, tuple[str, Any]] = {
    DriftStatus.BINNEN_MARGE: (
        "mb-badge-groen",
        gettext_lazy("Drift valt binnen de toegestane marge."),
    ),
    DriftStatus.BUITEN_MARGE: (
        "mb-badge-oranje",
        gettext_lazy(
            "Drift groter dan de marge - verklaarbaar, maar tel deze voorraad voor een exacte balans."
        ),
    ),
    DriftStatus.RODE_VLAG: (
        "mb-badge-rood",
        gettext_lazy(
            "Sinds de telling meer bio verbruikt dan er was - check je inkoop of recept. Zie de melding onder de tabel."
        ),
    ),
    DriftStatus.GEEN_TELLING: (
        "mb-badge-muted",
        gettext_lazy("Tel één keer je voorraad, dan rekent de massabalans vanaf daar."),
    ),
    DriftStatus.NIET_MEETBAAR: (
        "mb-badge-muted",
        gettext_lazy(
            "De eenheid kon niet naar gewicht worden gebracht (bijv. stuks) - geen vergelijking mogelijk."
        ),
    ),
}

# De badge-tekst op het scherm volgt de taal van de medewerker; de export (CSV/PDF) houdt de
# Nederlandse ``DRIFT_STATUS_LABEL``.
_BADGE_LABEL: dict[str, Any] = {
    DriftStatus.BINNEN_MARGE: gettext_lazy("Binnen marge"),
    DriftStatus.BUITEN_MARGE: gettext_lazy("Let op"),
    DriftStatus.RODE_VLAG: gettext_lazy("Controleer"),
    DriftStatus.GEEN_TELLING: gettext_lazy("Niet geteld"),
    DriftStatus.NIET_MEETBAAR: gettext_lazy("Niet meetbaar"),
}


def _decimaalteken(tekst: str) -> str:
    """Zet het decimaalpunt om naar het teken van de actieve taal (NL/DE/FR komma, EN punt)."""
    return tekst.replace(".", get_format("DECIMAL_SEPARATOR"))


def _fmt_kg(grams: Decimal) -> str:
    """Grammen -> leesbare kg met NL-komma, 1 decimaal (zoals de mockup: '50,0 kg')."""
    kg = (grams / Decimal(1000)).quantize(Decimal("0.1"))
    return _decimaalteken(f"{kg}") + " kg"


def _fmt_kg_signed(grams: Decimal) -> str:
    """Drift in kg met expliciet teken: +0,1 kg / -1,5 kg (0 zonder teken)."""
    kg = (grams / Decimal(1000)).quantize(Decimal("0.1"))
    if kg == 0:
        kg = kg.copy_abs()  # geen '-0,0'
    teken = "+" if kg > 0 else ""
    return _decimaalteken(f"{teken}{kg}") + " kg"


def _fmt_dag(dag: date | None) -> str | None:
    """Een teldatum kort in de taal van de medewerker ("28 sep")."""
    return date_format(dag, "j b") if dag else None


def _drift_class(status: str, drift_g: Decimal | None) -> str:
    """Kleur van het drift-getal: rood (rode vlag), groen (positief), oranje (tekort)."""
    if drift_g is None:
        return ""
    if status == DriftStatus.RODE_VLAG:
        return "mb-drift-neg-groot"
    return "mb-drift-pos" if drift_g >= 0 else "mb-drift-neg-klein"


def _regel_display(regel: MassabalansRegel) -> dict[str, Any]:
    """Vertaal één massabalans-regel naar wat de tabel toont (puur presentatie)."""
    css, tip = _BADGE_STYLE[regel.drift_status]
    return {
        "ingredient_id": regel.ingredient_id,
        "naam": regel.naam,
        "ingekocht": _fmt_kg(regel.ingekocht_g),
        "verbruikt": _fmt_kg(regel.verbruikt_g),
        "begin": _fmt_kg(regel.begin_g) if regel.begin_g is not None else None,
        "begin_datum": _fmt_dag(regel.begin_bron),
        "verwacht": _fmt_kg(regel.verwacht_g) if regel.verwacht_g is not None else None,
        "meetbaar": regel.meetbaar,
        "geteld": _fmt_kg(regel.geteld_g) if regel.geteld_g is not None else None,
        "drift": _fmt_kg_signed(regel.drift_g) if regel.drift_g is not None else None,
        "drift_sinds": _fmt_dag(regel.drift_sinds),
        "status": regel.drift_status,
        "badge_class": css,
        "badge_label": _BADGE_LABEL[regel.drift_status],
        "badge_tip": tip,
        "drift_class": _drift_class(regel.drift_status, regel.drift_g),
        "is_rode_vlag": regel.drift_status == DriftStatus.RODE_VLAG,
    }


def _stats(regels: list[MassabalansRegel]) -> dict[str, int]:
    """De samenvatting-tegels bovenaan: in orde / controleer / geteld / totaal."""
    return {
        "in_orde": sum(1 for r in regels if r.drift_status == DriftStatus.BINNEN_MARGE),
        "controleer": sum(1 for r in regels if r.drift_status == DriftStatus.RODE_VLAG),
        "geteld": sum(1 for r in regels if r.geteld_g is not None),
        "totaal": len(regels),
    }


def _resolve_periode(request: HttpRequest) -> tuple[MassabalansPeriodeForm, date, date, str]:
    """Lees de gekozen periode uit de GET-params (gedeeld door scherm + export).

    Ongeldige datum-invoer valt terug op de huidige maand i.p.v. te crashen; het
    ``form``-object komt mee zodat het scherm de selector + eventuele fout kan tonen.
    """
    form = MassabalansPeriodeForm(request.GET)
    if form.is_valid():
        return (
            form,
            form.cleaned_data["start"],
            form.cleaned_data["end"],
            form.cleaned_data["preset"],
        )
    start, end = MassabalansPeriodeForm.default_range()
    return form, start, end, MassabalansPeriodeForm.HUIDIGE_MAAND


def _export_qs(preset: str, start: date, end: date) -> str:
    """De querystring die de export-links de actieve periode meegeeft."""
    if preset == MassabalansPeriodeForm.AANGEPAST:
        return urlencode({"van": start.isoformat(), "tot": end.isoformat()})
    return urlencode({"preset": preset})


def _export_filename(start: date, end: date, ext: str) -> str:
    """Leesbare downloadnaam (on-the-fly, niet opgeslagen): massabalans-<van>-<tot>.<ext>."""
    return f"massabalans-{start.isoformat()}-{end.isoformat()}.{ext}"


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@schakelaar_vereist("organic_admin_enabled")
@require_GET
def massabalans_page(request: HttpRequest) -> HttpResponse:
    """Toon de bio-massabalans per ingredient over de gekozen periode (read-only)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    form, start, end, preset = _resolve_periode(request)

    with verzamel_versiefouten() as versiefouten:
        regels = compute_massabalans(tenant, start, end)
    display = [_regel_display(r) for r in regels]

    context = {
        "form": form,
        "preset": preset,
        "start": start,
        "end": end,
        "periode_label": periode_label(start, end, lokaal=True),
        "periode_bereik": periode_bereik(start, end, lokaal=True),
        "regels": display,
        "rode_vlaggen": [r for r in display if r["is_rode_vlag"]],
        # Een receptversie die niet door te rekenen was: die dag telde het huidige recept.
        "versiefouten": versiefouten,
        "stats": _stats(regels),
        "marge_pct": int(DRIFT_MARGE_PCT),
        "voorraad_url": reverse("sourcing:voorraad_tellingen_bulk_invoeren"),
        "archiveer_url": reverse("sourcing:massabalans_archiveer"),
        "archieven": MassabalansArchief.objects.for_tenant(tenant),
        "export_qs": _export_qs(preset, start, end),
    }
    return render(request, "sourcing/massabalans.html", context)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@schakelaar_vereist("organic_admin_enabled")
@require_GET
def massabalans_export_csv(request: HttpRequest) -> HttpResponse:
    """Download de massabalans als CSV (on-the-fly, achter auth; niet opgeslagen)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    _form, start, end, _preset = _resolve_periode(request)
    with verzamel_versiefouten() as versiefouten:
        regels = compute_massabalans(tenant, start, end)
    content = build_massabalans_csv(
        regels,
        bakkerij=tenant.name,
        periode_label=periode_titel(start, end),
        gegenereerd=timezone.localtime().strftime("%d-%m-%Y %H:%M"),
        versiefouten=versiefouten,
    )
    response = HttpResponse(content, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="{_export_filename(start, end, "csv")}"'
    )
    return response


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@schakelaar_vereist("organic_admin_enabled")
@require_GET
def massabalans_export_pdf(request: HttpRequest) -> HttpResponse:
    """Toon de massabalans als PDF in een tabblad (on-the-fly, achter auth; niet opgeslagen)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    _form, start, end, _preset = _resolve_periode(request)
    with verzamel_versiefouten() as versiefouten:
        regels = compute_massabalans(tenant, start, end)
    content = build_massabalans_pdf(
        regels,
        bakkerij=tenant.name,
        periode_label=periode_titel(start, end),
        gegenereerd=timezone.localtime().strftime("%d-%m-%Y %H:%M"),
        versiefouten=versiefouten,
    )
    response = HttpResponse(content, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{_export_filename(start, end, "pdf")}"'
    return response


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@schakelaar_vereist("organic_admin_enabled")
@ratelimit(key="user", rate="20/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def massabalans_archiveer(request: HttpRequest) -> JsonResponse:
    """Bevries de gekozen periode handmatig ('Archiveer nu') -> nieuwe, onveranderlijke versie.

    POST /leveringen/massabalans/archiveer/ (JSON: periode_start, periode_end). Append-only:
    maakt altijd een nieuwe versie. Een lege/niet-bio periode -> 400 (niets te archiveren).
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    serializer = MassabalansArchiveerSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    archief = archiveer_massabalans(
        tenant,
        serializer.validated_data["periode_start"],
        serializer.validated_data["periode_end"],
    )
    if archief is None:
        return JsonResponse(
            {"error": _("Geen biologische activiteit in deze periode - niets om te archiveren.")},
            status=400,
        )

    log_activity(
        tenant=tenant,
        actor=request.user,
        action="massabalans_gearchiveerd",
        target_type="massabalansarchief",
        target_id=archief.pk,
        target_label=archief.periode_label,
        request=request,
    )
    return JsonResponse(
        {
            "id": archief.pk,
            "periode_label": archief.periode_label,
            "gegenereerd_at": archief.gegenereerd_at.isoformat(),
            "download_url": reverse("sourcing:massabalans_archief_download", args=[archief.pk]),
        },
        status=201,
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@schakelaar_vereist("organic_admin_enabled")
@require_GET
def massabalans_archief_download(request: HttpRequest, archief_id: int) -> HttpResponse:
    """Download een bevroren massabalans-PDF achter auth (tenant-scoped, nooit kale media-URL)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    archief = get_object_or_404(MassabalansArchief, pk=archief_id, tenant=tenant)
    if not archief.pdf_file:
        raise Http404("Geen PDF voor dit archief.")

    pdf_bytes = archief.pdf_file.read()
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'inline; filename="massabalans-'
        f'{archief.periode_start.isoformat()}-{archief.periode_end.isoformat()}.pdf"'
    )
    return response
