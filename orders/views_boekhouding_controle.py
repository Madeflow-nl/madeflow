"""Boekhouding-controle-scherm (drift-verklaren): afwijkingen zien en wegzetten.

Owner-only backoffice-view onder Rapportage, zusterpagina van Uitbetalingen
(`payments/views_payout.py`). Read-side: leest uitsluitend de opgeslagen
``AccountingDriftFinding``-rijen + de acks (geen Moneybird-call). POST verklaart een
afwijking via `DriftAckForm` -> `acknowledge_drift_finding` -> PRG. Zie
``docs/features/reconciliatie.md`` sectie "Verklaren".
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render

from core.mixins import role_required
from core.models import TenantStaff
from orders.forms import DriftAckForm
from orders.models import AccountingDriftFinding, DriftStatus
from orders.models.drift import ACKABLE_RECORD_TYPES
from orders.services.accounting_drift import ack_value_for, drift_findings_for_screen
from orders.services.accounting_packages import package_overview
from orders.services.accounting_sync import get_accounting_config
from orders.services.drift_ack import acknowledge_drift_finding

# Eindtoetsen per maand: de detailregel zegt zelf wat er speelt (Moneybird, Exact, SnelStart).
_EINDTOETS = ("vat_report", "uncategorized", "exact_month", "snelstart_month")
_MONTH_CHECKS = ("exact_month", "snelstart_month")


def _to_row(finding: AccountingDriftFinding) -> dict[str, Any]:
    """Map een finding naar de template-context (geen herberekening)."""
    expected: Decimal | None = (
        abs(finding.expected_total) if finding.expected_total is not None else None
    )
    return {
        "record_type": finding.record_type,
        "record_id": finding.record_id,
        "label": finding.label or finding.record_date.strftime("%d-%m-%Y"),
        # Bij de eindtoets zegt de detailregel zelf wat er ontbreekt (memoriaal na cutover).
        "is_missing": finding.status == DriftStatus.MISSING
        and finding.record_type not in _EINDTOETS,
        # Alleen een afwijkend bedrag is te verklaren (niet "verdwenen" of "niet gecontroleerd").
        "ackable": finding.record_type in ACKABLE_RECORD_TYPES
        and finding.status == DriftStatus.AMOUNT_MISMATCH
        and ack_value_for(finding) is not None,
        "is_eindtoets": finding.record_type in _EINDTOETS,
        "detail": finding.detail,
        # Bij Exact is booked_total de afwijking in totaal (voor verklaren); de detailregel
        # zegt per rekening en btw-code wat er verschilt, dus geen "geboekt/verwacht".
        "booked": None if finding.record_type in _MONTH_CHECKS else finding.booked_total,
        "expected": expected,
    }


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def boekhouding_controle(request: HttpRequest) -> HttpResponse:
    """Toon de afwijkingen die de controle vond en laat ze verklaren."""
    tenant = request.tenant  # type: ignore[attr-defined]

    if request.method == "POST":
        form = DriftAckForm(request.POST, tenant=tenant)
        if form.is_valid():
            acknowledge_drift_finding(
                tenant,
                form.cleaned_data["record_type"],
                form.cleaned_data["record_id"],
                user=request.user,
                request=request,
            )
        # PRG naar het scherm zelf (geen next-param -> geen open-redirect-oppervlak).
        return redirect("orders:boekhouding_controle")

    open_problems, verklaard, last_checked = drift_findings_for_screen(tenant)
    context = {
        "coupled": get_accounting_config(tenant) is not None,
        "open_rows": [_to_row(f) for f in open_problems],
        "verklaard_rows": [_to_row(f) for f in verklaard],
        "last_checked": last_checked,
        # Per pakket wat er geboekt is en wat de bakker zelf boekt (COMMIT_6e), ook na ontkoppelen.
        "overview": package_overview(tenant),
    }
    return render(request, "orders/boekhouding_controle.html", context)
