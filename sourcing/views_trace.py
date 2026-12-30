"""Read-only trace-scherm (sourcing C10b).

Een dunne view (alleen HTTP/render): de herleidbaarheid leeft in ``sourcing.services.trace``.
Twee tabs per de mockup ``docs/mockups/skal_trace_2026-06-15.html``: trace terug (product +
bakdag -> leveringen) en trace vooruit (levering -> producten). De keuze loopt via
``TraceTerugForm``/``TraceVooruitForm`` (buitendeur, tenant-scoped); deze view vertaalt de
service-dataclasses naar leesbare tekst (grammen -> kg/g, datums NL).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, NamedTuple
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format, get_format
from django.utils.text import slugify
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from core.mixins import role_required, schakelaar_vereist
from core.models import TenantStaff
from sourcing.forms import MAANDEN_NL, TraceTerugForm, TraceVooruitForm
from sourcing.pdf.trace_pdf import build_trace_terug_pdf, build_trace_vooruit_pdf
from sourcing.services.trace import TraceTerug, TraceVooruit, trace_terug, trace_vooruit
from sourcing.services.versiefouten import verzamel_versiefouten


def _datum_nl(d: date, lokaal: bool = False) -> str:
    """Datum als '1 mei 2026'; ``lokaal`` zet de maandnaam in de actieve taal (alleen het scherm)."""
    if lokaal:
        return date_format(d, "j F Y")
    return f"{d.day} {MAANDEN_NL[d.month]} {d.year}"


def _gram_label(grams: Decimal, lokaal: bool = False) -> str:
    """Grammen leesbaar: >=1 kg in kg met NL-komma, anders hele grammen ('2,4 kg' / '18 g').

    ``lokaal`` gebruikt het decimaalteken van de actieve taal (alleen het scherm).
    """
    if grams >= 1000:
        kg = (grams / Decimal(1000)).quantize(Decimal("0.1"))
        teken = get_format("DECIMAL_SEPARATOR") if lokaal else ","
        return f"{kg}".replace(".", teken) + " kg"
    return f"{int(grams.quantize(Decimal('1')))} g"


def _venster_label(start: date, eind: date | None, lokaal: bool = False) -> str:
    """FIFO-venster in woorden; open venster = 'vanaf <datum> (lopend)'."""
    if eind is None:
        if lokaal:
            return _("vanaf %(datum)s (lopend)") % {"datum": _datum_nl(start, lokaal)}
        return f"vanaf {_datum_nl(start)} (lopend)"
    maand = date_format(start, "F") if lokaal else MAANDEN_NL[start.month]
    return f"{start.day} {maand} - {_datum_nl(eind, lokaal)}"


def _terug_display(result: TraceTerug, lokaal: bool = False) -> dict[str, Any]:
    return {
        "product_naam": result.product_naam,
        "bakdag": _datum_nl(result.bakdag, lokaal),
        "ingredienten": [
            {
                "naam": ing.naam,
                "is_organic": ing.is_organic,
                "hoeveelheid": (
                    _("%(hoeveelheid)s/stuk")
                    % {"hoeveelheid": _gram_label(ing.gram_per_stuk, True)}
                    if lokaal
                    else _gram_label(ing.gram_per_stuk) + "/stuk"
                ),
                "leveringen": [
                    {
                        "datum": _datum_nl(lev.leveringsdatum, lokaal),
                        "leverancier": lev.leverancier,
                        "traceercode": lev.traceercode,
                        "hoeveelheid": lev.hoeveelheid_label,
                        "dekt_bakdag": lev.dekt_bakdag,
                    }
                    for lev in ing.leveringen
                ],
            }
            for ing in result.ingredienten
        ],
    }


def _vooruit_display(result: TraceVooruit, lokaal: bool = False) -> dict[str, Any]:
    return {
        "leveringsdatum": _datum_nl(result.leveringsdatum, lokaal),
        "leverancier": result.leverancier,
        "traceercode": result.traceercode,
        "ingredienten": [
            {
                "naam": ing.naam,
                "venster": _venster_label(ing.venster_start, ing.venster_eind, lokaal),
                "producten": [{"naam": p.naam, "aantal": p.aantal} for p in ing.producten],
            }
            for ing in result.ingredienten
        ],
    }


class _Resolved(NamedTuple):
    """De keuze van het trace-scherm, opgelost via de Forms (gedeeld door scherm + export)."""

    terug_form: TraceTerugForm
    vooruit_form: TraceVooruitForm
    mode: str
    terug: TraceTerug | None
    vooruit: TraceVooruit | None


def _resolve_trace(request: HttpRequest, tenant: Any) -> _Resolved:
    """Lees product+bakdag of levering uit de GET-params en draai de bijbehorende trace.

    De waarden lopen altijd via de Form (buitendeur, tenant-scoped); deze helper voedt zowel
    het scherm als het PDF-export-endpoint zodat er één pad/validatie is.
    """
    terug_data = request.GET if "product" in request.GET else None
    vooruit_data = request.GET if "levering" in request.GET else None

    terug_form = TraceTerugForm(terug_data, tenant=tenant)
    vooruit_form = TraceVooruitForm(vooruit_data, tenant=tenant)
    mode = "vooruit" if vooruit_data is not None else "terug"

    terug = None
    vooruit = None
    if terug_data is not None and terug_form.is_valid():
        terug = trace_terug(
            tenant, terug_form.cleaned_data["product"], terug_form.cleaned_data["bakdag"]
        )
    if vooruit_data is not None and vooruit_form.is_valid():
        vooruit = trace_vooruit(tenant, vooruit_form.cleaned_data["levering"])

    return _Resolved(terug_form, vooruit_form, mode, terug, vooruit)


def _terug_export_qs(result: TraceTerug | None) -> str | None:
    """De querystring waarmee de export-link dezelfde terug-keuze terugkrijgt."""
    if result is None:
        return None
    return urlencode({"product": result.product_id, "bakdag": result.bakdag.isoformat()})


def _vooruit_export_qs(result: TraceVooruit | None) -> str | None:
    """De querystring waarmee de export-link dezelfde vooruit-keuze terugkrijgt."""
    if result is None:
        return None
    return urlencode({"levering": result.levering_id})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@schakelaar_vereist("organic_admin_enabled")
@require_GET
def trace_page(request: HttpRequest) -> HttpResponse:
    """Toon de trace (terug of vooruit) op basis van de gekozen invoer (read-only)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    with verzamel_versiefouten() as versiefouten:
        resolved = _resolve_trace(request, tenant)

    context = {
        # Een receptversie die niet door te rekenen was: die dag telde het huidige recept.
        "versiefouten": versiefouten,
        "terug_form": resolved.terug_form,
        "vooruit_form": resolved.vooruit_form,
        "mode": resolved.mode,
        "terug": _terug_display(resolved.terug, True) if resolved.terug is not None else None,
        "vooruit": (
            _vooruit_display(resolved.vooruit, True) if resolved.vooruit is not None else None
        ),
        "terug_export_qs": _terug_export_qs(resolved.terug),
        "vooruit_export_qs": _vooruit_export_qs(resolved.vooruit),
    }
    return render(request, "sourcing/trace.html", context)


def _terug_filename(result: TraceTerug) -> str:
    """Leesbare downloadnaam: trace-terug-<bakdag>-<product>.pdf."""
    slug = slugify(result.product_naam) or f"product-{result.product_id}"
    return f"trace-terug-{result.bakdag.isoformat()}-{slug}.pdf"


def _vooruit_filename(result: TraceVooruit) -> str:
    """Leesbare downloadnaam: trace-vooruit-<leveringsdatum>-<leverancier>.pdf."""
    slug = slugify(result.leverancier or "") or f"levering-{result.levering_id}"
    return f"trace-vooruit-{result.leveringsdatum.isoformat()}-{slug}.pdf"


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@schakelaar_vereist("organic_admin_enabled")
@require_GET
def trace_export_pdf(request: HttpRequest) -> HttpResponse:
    """Toon het trace-rapport als PDF in een tabblad (recall-document; on-the-fly achter auth)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    resolved = _resolve_trace(request, tenant)
    gegenereerd = timezone.localtime().strftime("%d-%m-%Y %H:%M")

    if resolved.mode == "vooruit" and resolved.vooruit is not None:
        content = build_trace_vooruit_pdf(
            _vooruit_display(resolved.vooruit), bakkerij=tenant.name, gegenereerd=gegenereerd
        )
        filename = _vooruit_filename(resolved.vooruit)
    elif resolved.terug is not None:
        content = build_trace_terug_pdf(
            _terug_display(resolved.terug), bakkerij=tenant.name, gegenereerd=gegenereerd
        )
        filename = _terug_filename(resolved.terug)
    else:
        # Fail-closed: geen geldige keuze -> terug naar het scherm i.p.v. een leeg document.
        terug = f"{reverse('sourcing:trace_page')}?{request.GET.urlencode()}"
        return redirect(terug)

    response = HttpResponse(content, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    return response
