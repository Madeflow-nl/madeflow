"""Eindtoets: klopt de btw in het btw-rapport van Moneybird, en staat er niets op Ongecategoriseerd?

De definitie van klaar uit ADR-0014, elke nacht per maand vanaf de cutover (oktober 2026):
(a) de verkoop-btw per tarief in ``reports/tax`` is gelijk aan de btw die MadeFlow verwacht op
    basis van wat het zelf verstuurde; (b) de omzet op "Ongecategoriseerde inkomsten"
    (``account_id`` 81180.02) is 0.

Verwachting: MadeFlow bouwt per gesynct document (externe dagomzet-factuur, factuur,
creditnota) exact dezelfde regels als de push (``moneybird.ledger_lines``) en rekent de btw
per regel zoals Moneybird (``pricing.vat.vat_from_incl``, spike f). Daarom is de tolerantie
EUR 0,00: elke cent verschil betekent een document dat mist, dubbel staat of met de hand is
gewijzigd (zelfde lat als ``AMOUNT_TOLERANCE`` in de drift). Niet het netto saldo van "Te
betalen btw": dat bevat ook de afdracht van het vorige kwartaal (besluit 27 sep).

Read-only richting Moneybird. Een API-fout of een niet te vinden rekening = "niet
gecontroleerd", nooit een vals ok of vals alarm.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import partial
from typing import TYPE_CHECKING, Any

from django.db.models import Q
from django.utils import timezone

from core.exceptions import AccountingSyncError
from orders.models import AccountingDriftFinding, DailyRevenue, Invoice
from orders.models.accounting import DailyRevenueDocumentType
from orders.services.accounting_drift import finding_is_acked
from orders.services.accounting_sent_vat import daily_revenue_sent_vat, invoice_sent_vat
from orders.services.accounting_sync import external_invoice_cutover
from orders.services.providers import moneybird_reports

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import AccountingConfig

logger = logging.getLogger(__name__)

VAT_REPORT = "vat_report"
UNCATEGORIZED = "uncategorized"
UNCATEGORIZED_ACCOUNT_ID = "81180.02"
MONTHS_BACK = (
    3  # lopende maand plus drie terug: een kwartaal blijft in beeld tot en met de aangiftemaand
)

_MONTH_NAMES = (
    "januari", "februari", "maart", "april", "mei", "juni",
    "juli", "augustus", "september", "oktober", "november", "december",
)  # fmt: skip


@dataclass(frozen=True)
class VatCheck:
    """Uitkomst van één controle over één maand."""

    kind: str
    month: date
    status: str  # "ok" | "amount_mismatch" | "unchecked"
    expected: Decimal | None
    booked: Decimal | None
    detail: str

    @property
    def label(self) -> str:
        what = "btw-controle" if self.kind == VAT_REPORT else "ongecategoriseerde omzet"
        return f"{what} {_MONTH_NAMES[self.month.month - 1]} {self.month.year}"

    @property
    def record_id(self) -> int:
        """Stabiele sleutel per maand voor de finding-upsert: ``YYYYMM``."""
        return self.month.year * 100 + self.month.month


def months_to_check(today: date) -> list[date]:
    """Eerste dagen van de te controleren maanden: vanaf de cutover, hooguit ``MONTHS_BACK`` terug."""
    first = external_invoice_cutover().replace(day=1)
    months: list[date] = []
    year, month = today.year, today.month
    for _ in range(MONTHS_BACK + 1):
        start = date(year, month, 1)
        if start < first:
            break
        months.append(start)
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)
    return sorted(months)


def _month_end(start: date) -> date:
    nxt = date(start.year + 1, 1, 1) if start.month == 12 else date(start.year, start.month + 1, 1)
    return date.fromordinal(nxt.toordinal() - 1)


def expected_sales_tax(
    config: AccountingConfig, tenant: Tenant, start: date, end: date
) -> dict[Decimal, Decimal]:
    """Verwachte verkoop-btw per tarief uit de door MadeFlow verstuurde documenten van één maand."""
    totals: dict[Decimal, Decimal] = {}

    def add_snapshot(snapshot: dict[str, Any]) -> None:
        for rate_str, vat_str in snapshot.items():
            rate = Decimal(rate_str)
            totals[rate] = totals.get(rate, Decimal("0")) + Decimal(vat_str)

    days = DailyRevenue.objects.filter(
        tenant=tenant,
        accounting_sync_status="synced",
        accounting_document_type=DailyRevenueDocumentType.EXTERNAL_INVOICE,
    ).filter(
        Q(booking_date__range=(start, end)) | Q(booking_date__isnull=True, date__range=(start, end))
    )
    for day in days:
        # Momentopname van wat er verstuurd is; alleen zonder opname herberekenen.
        add_snapshot(
            day.accounting_sent_vat or daily_revenue_sent_vat(config, day.to_export_dict())
        )

    invoices = Invoice.objects.filter(
        tenant=tenant, accounting_sync_status="synced", invoice_date__range=(start, end)
    ).select_related("tenant")
    for invoice in invoices:
        add_snapshot(
            invoice.accounting_sent_vat or invoice_sent_vat(config, invoice.to_export_dict())
        )
    return totals


def _journals_after_cutover(tenant: Tenant, start: date, end: date) -> int:
    """Geboekte memorialen met een boekdatum in deze maand, op of na de cutover.

    Die horen er na de omschakeling niet te zijn (bijv. een te late release) en staan
    niet in het btw-rapport; zonder deze telling zou de eindtoets ze als "ok" missen.
    """
    cutover = external_invoice_cutover()
    lo = max(start, cutover)
    if lo > end:
        return 0
    return (
        DailyRevenue.objects.filter(
            tenant=tenant,
            accounting_sync_status="synced",
            accounting_document_type=DailyRevenueDocumentType.JOURNAL,
        )
        .filter(
            Q(booking_date__range=(lo, end)) | Q(booking_date__isnull=True, date__range=(lo, end))
        )
        .count()
    )


def _check_vat_report(config: AccountingConfig, tenant: Tenant, month: date) -> VatCheck:
    period = month.strftime("%Y%m")
    try:
        expected = expected_sales_tax(config, tenant, month, _month_end(month))
        booked = moneybird_reports.fetch_sales_tax_by_rate(config, period)
    except AccountingSyncError as exc:
        return VatCheck(VAT_REPORT, month, "unchecked", None, None, f"Niet gecontroleerd: {exc}")
    journals = _journals_after_cutover(tenant, month, _month_end(month))
    diffs = (
        [
            f"{journals} dagomzet-boeking(en) als memoriaal geboekt na de omschakeling; "
            "die staan niet in het btw-rapport"
        ]
        if journals
        else []
    )
    diffs += [
        f"{(rate * 100).normalize():f}%: rapport {booked.get(rate, Decimal('0'))}, verwacht {expected.get(rate, Decimal('0'))}"
        for rate in sorted(set(expected) | set(booked))
        if booked.get(rate, Decimal("0")) != expected.get(rate, Decimal("0"))
    ]
    exp_total = sum(expected.values(), Decimal("0"))
    booked_total = sum(booked.values(), Decimal("0"))
    if diffs:
        # Een memoriaal na de cutover ontbreekt in het rapport: "missing", nooit te verklaren.
        # Anders dempt een verklaring op het verschil hem stil (koude blik 15 okt).
        status = "missing" if journals else "amount_mismatch"
        return VatCheck(VAT_REPORT, month, status, exp_total, booked_total, "; ".join(diffs) + ".")
    return VatCheck(
        VAT_REPORT, month, "ok", exp_total, booked_total, "Btw-rapport sluit op de verwachting."
    )


def _check_uncategorized(config: AccountingConfig, month: date) -> VatCheck:
    ledger_id = next(
        (
            str(a.get("id"))
            for a in (config.credentials or {}).get("ledger_accounts", [])
            if str(a.get("account_id")) == UNCATEGORIZED_ACCOUNT_ID
        ),
        "",
    )
    if not ledger_id:
        return VatCheck(
            UNCATEGORIZED, month, "unchecked", None, None,
            "Niet gecontroleerd: rekening Ongecategoriseerde inkomsten niet gevonden; ververs de grootboeklijst.",
        )  # fmt: skip
    try:
        revenue = moneybird_reports.fetch_revenue_by_ledger(config, month.strftime("%Y%m"))
    except AccountingSyncError as exc:
        return VatCheck(UNCATEGORIZED, month, "unchecked", None, None, f"Niet gecontroleerd: {exc}")
    value = revenue.get(ledger_id, Decimal("0"))
    if value != 0:
        return VatCheck(
            UNCATEGORIZED, month, "amount_mismatch", Decimal("0"), value,
            f"EUR {value} omzet staat op Ongecategoriseerde inkomsten.",
        )  # fmt: skip
    return VatCheck(
        UNCATEGORIZED, month, "ok", Decimal("0"), value, "Geen ongecategoriseerde omzet."
    )


def _open_months(tenant: Tenant) -> list[date]:
    """Maanden met een open afwijking, memoriaal of "niet gecontroleerd": blijven gecontroleerd tot ze kloppen."""
    rows = AccountingDriftFinding.objects.for_tenant(tenant).filter(
        record_type__in=(VAT_REPORT, UNCATEGORIZED),
        status__in=("amount_mismatch", "missing", "unchecked"),
    )
    return [row.record_date for row in rows]


def _safe(kind: str, month: date, check: Callable[[], VatCheck]) -> VatCheck:
    """Elke fout in één controle = "niet gecontroleerd"; de rest van de nachtrun gaat door."""
    try:
        return check()
    except Exception as exc:  # noqa: BLE001
        logger.exception("accounting_vat_check_failed")
        return VatCheck(kind, month, "unchecked", None, None, f"Niet gecontroleerd: {exc}")


def run_vat_check(config: AccountingConfig, today: date) -> list[VatCheck]:
    """Draai de eindtoets voor de te controleren maanden plus maanden met een open afwijking.

    Alleen Moneybird met credentials. Nooit een exception naar de caller: een fout wordt per
    controle "niet gecontroleerd" (``_safe``), zodat de drift van die nacht wel bewaard wordt.
    """
    creds = config.credentials or {}
    if config.provider != "moneybird" or not creds.get("administration_id"):
        return []
    tenant = config.tenant
    months = sorted(set(months_to_check(today)) | set(_open_months(tenant)))
    results: list[VatCheck] = []
    for month in months:
        results.append(_safe(VAT_REPORT, month, partial(_check_vat_report, config, tenant, month)))
        results.append(_safe(UNCATEGORIZED, month, partial(_check_uncategorized, config, month)))
    return results


def persist_vat_findings(tenant: Tenant, results: list[VatCheck]) -> None:
    """Sla de eindtoets op als ``AccountingDriftFinding`` (upsert per soort en maand).

    Zelfde opslag als de drift, dus het bestaande alarm (``accounting_drift_detected``) en
    het controle-scherm nemen een afwijking vanzelf mee. Een eindtoets-afwijking heeft
    per verschilbedrag te verklaren (ack-scope per soort), besluit 27 sep.
    """
    # audit: geen gebruikersactie - nachtelijke reconciliatie
    checked_at = timezone.now()
    for result in results:
        if result.status == "unchecked":
            previous = (
                AccountingDriftFinding.objects.for_tenant(tenant)
                .filter(record_type=result.kind, record_id=result.record_id)
                .first()
            )
            # Een mislukte controle wist nooit een eerder gevonden, onverklaarde afwijking
            # (of memoriaal).
            # Was die wel verklaard, dan wordt het "niet gecontroleerd": anders blijft de
            # maand stil gedempt terwijl niemand meer controleert (koude blik 15 okt).
            if previous is not None and (
                previous.status == "missing"
                or (previous.status == "amount_mismatch" and not finding_is_acked(previous))
            ):
                base = previous.detail.split(" Laatste controle mislukt:")[0]
                previous.detail = f"{base} Laatste controle mislukt: {result.detail}"
                previous.checked_at = checked_at
                previous.save(update_fields=["detail", "checked_at"])
                continue
        AccountingDriftFinding.objects.update_or_create(
            tenant=tenant,
            record_type=result.kind,
            record_id=result.record_id,
            defaults={
                "record_date": result.month,
                "label": result.label,
                "status": result.status,
                "expected_total": result.expected,
                "booked_total": result.booked,
                "detail": result.detail,
                "checked_at": checked_at,
            },
        )
