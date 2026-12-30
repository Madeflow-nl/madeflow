"""Rapportage page-shell + gedeelde queryset/filter helpers.

Bevat de page-render plus de drie helpers die door de andere
reports_*-peer-files worden geimporteerd: `_get_date_range`,
`_base_orderline_qs`, `_apply_filters`.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from django import forms
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from core.constants import REVENUE_STATUSES
from core.mixins import role_required
from core.models import TenantStaff
from orders.models import AccountingConfig, OrderLine, PickupLocation
from orders.services.rapportage_periode import DATUM_BESTELD, DATUM_LEVER, datum_keuze, op_dag


def _get_date_range(period: str, offset: int = 0) -> tuple[date, date]:
    """Return (date_from, date_to) for the given period string and offset.

    offset=0 is the current period, offset=-1 is the previous period, etc.
    """
    today = timezone.localdate()

    if period == "day":
        day = today + timedelta(days=offset)
        return day, day
    elif period == "month":
        # Shift month by offset
        month = today.month + offset
        year = today.year
        while month < 1:
            month += 12
            year -= 1
        while month > 12:
            month -= 12
            year += 1
        first = date(year, month, 1)
        if month == 12:
            last = date(year, 12, 31)
        else:
            last = date(year, month + 1, 1) - timedelta(days=1)
        return first, last
    elif period == "quarter":
        q_month = ((today.month - 1) // 3) * 3 + 1
        # Shift quarter by offset (each quarter = 3 months)
        shifted_month = q_month + offset * 3
        year = today.year
        while shifted_month < 1:
            shifted_month += 12
            year -= 1
        while shifted_month > 12:
            shifted_month -= 12
            year += 1
        first = date(year, shifted_month, 1)
        end_month = shifted_month + 2
        end_year = year
        if end_month > 12:
            end_month -= 12
            end_year += 1
        last = (
            date(end_year, end_month + 1, 1) - timedelta(days=1)
            if end_month < 12
            else date(end_year, 12, 31)
        )
        return first, last
    elif period == "year":
        year = today.year + offset
        return date(year, 1, 1), date(year, 12, 31)
    else:
        # week
        monday = today - timedelta(days=today.weekday()) + timedelta(weeks=offset)
        sunday = monday + timedelta(days=6)
        return monday, sunday


def _base_orderline_qs(
    tenant: Any, date_from: date, date_to: date, datum: str = DATUM_BESTELD
) -> Any:
    """Base OrderLine queryset filtered on tenant, status and date range.

    ``datum``: op welke dag een regel telt, de besteldag (standaard, voor de boekhoud-exports)
    of de afhaal-/bezorgdag (``DATUM_LEVER``, de rapportage); zie ``rapportage_periode``.
    """
    qs = (
        OrderLine.objects.filter(
            order__tenant=tenant,
            order__status__in=REVENUE_STATUSES,
        )
        # Split parents zijn dood voor business logic — alleen audit trail.
        # Zie docs/reference/ORDER_SPLIT_INVARIANTS.md
        .exclude(order__is_split_parent=True)
        # Interne bestellingen (eigen verkooppunt) zijn geen verkoop.
        .exclude(order__created_via="intern")
    )
    return op_dag(qs, datum, date_from, date_to)


class RapportDatumForm(forms.Form):
    """Op welke dag de rapportage omzet telt: afhaal-/bezorgdag (standaard) of besteldag."""

    datum = forms.ChoiceField(
        choices=[(DATUM_LEVER, DATUM_LEVER), (DATUM_BESTELD, DATUM_BESTELD)], required=False
    )


def _datum(request: HttpRequest) -> str:
    """De dagkeuze uit de querystring; ongeldig of leeg is de afhaal-/bezorgdag."""
    form = RapportDatumForm(request.GET)
    return datum_keuze(form.cleaned_data["datum"] if form.is_valid() else None)


def _rapport_qs(request: HttpRequest, tenant: Any, date_from: date, date_to: date) -> Any:
    """Orderregels zoals de rapportage ze telt: gekozen dag, t/m vandaag, met de filters.

    Wat na vandaag al besteld is, is prognose en zit hier niet in (``_prognose_qs``).
    """
    datum = _datum(request)
    eind = min(date_to, timezone.localdate())
    return _apply_filters(_base_orderline_qs(tenant, date_from, eind, datum), request)


def _prognose_qs(request: HttpRequest, tenant: Any, date_to: date) -> Any | None:
    """Al besteld voor ná vandaag t/m het einde van de periode, of None als die voorbij is."""
    vandaag = timezone.localdate()
    if date_to <= vandaag:
        return None
    datum = _datum(request)
    qs = _base_orderline_qs(tenant, vandaag + timedelta(days=1), date_to, datum)
    return _apply_filters(qs, request)


def _apply_filters(qs: Any, request: HttpRequest) -> Any:
    """Apply optional location/payment/channel filters to an OrderLine queryset."""
    location = request.GET.get("location")
    payment = request.GET.get("payment")
    channel = request.GET.get("channel")
    if location:
        qs = qs.filter(order__pickup_location_id=int(location))
    if payment:
        qs = qs.filter(order__payment_method=payment)
    if channel:
        qs = qs.filter(order__fulfilment_type=channel)
    return qs


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def reports_page(request: HttpRequest) -> HttpResponse:
    """Render the reports page shell (data loaded via AJAX)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    locations = list(
        PickupLocation.objects.filter(tenant=tenant, is_active=True)
        .order_by("name")
        .values("id", "name")
    )
    # Accounting provider info for sync button
    accounting_provider = ""
    accounting_active = False
    try:
        config = tenant.accounting_config
        if config.is_active and tenant.accounting_enabled:
            accounting_active = True
            accounting_provider = config.get_provider_display()
    except AccountingConfig.DoesNotExist:
        pass

    # Export format: prefer tenant field, fallback to active config provider
    export_format = tenant.accounting_export_format
    if not export_format and accounting_active:
        try:
            export_format = tenant.accounting_config.provider
        except AccountingConfig.DoesNotExist:
            pass
    export_format_label = dict(tenant.EXPORT_FORMAT_CHOICES).get(export_format, export_format)

    return render(
        request,
        "orders/reports.html",
        {
            "pickup_locations_json": locations,
            "locations": locations,
            "accounting_enabled": tenant.accounting_enabled,
            "accounting_active": accounting_active,
            "accounting_provider": accounting_provider,
            "export_format": export_format,
            "export_format_label": export_format_label,
        },
    )
