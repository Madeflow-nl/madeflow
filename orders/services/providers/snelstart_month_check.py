"""Eindtoets per maand voor SnelStart: wat MadeFlow verstuurde naast wat er in SnelStart staat.

Drie aanroepen per maand (leesproef 30 nov 2026, PLAN_SNELSTART_PDF_EN_TERUGLEZEN, keuze 1a):

- **Dagomzet**: ``grootboekmutaties`` van het kasdagboek uit de inrichting. Alleen de eigen
  boekstukken (``MF<bron>``) tellen; de bakker boekt zelf ook in zijn kas. Per boekstuk per
  rekening het bedrag (debet min credit) naast de snapshot van de aangekomen poging. De btw-
  rekeningen kent MadeFlow niet bij id: wat niet op een omzet-, betaal- of kasrekening staat, is
  btw en wordt als één bedrag vergeleken.
- **Facturen**: ``verkoopfacturen`` met ``FactuurDatum`` in de maand; per factuurnummer het
  bedrag inclusief btw naast de gesyncte facturen van MadeFlow. Facturen die de bakker zelf in
  SnelStart maakte, tellen niet.
- **Ontvangsten**: ``grootboekmutaties`` van het memoriaaldagboek; per boekstuk ``MFO<nummer>``
  credit min debet op de factuurregels naast de geboekte ontvangst.

Een eigen boekstuk in SnelStart dat MadeFlow niet verstuurde, is ook een verschil. Alleen
lezen, niets herstellen. SnelStart onbereikbaar of geen toegang: "niet uitgevoerd".
"""

from __future__ import annotations

import re
from calendar import monthrange
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from core.exceptions import AccountingSyncError
from orders.services.providers.exact_month_check import (
    DIFFERENT,
    NOT_RUN,
    MonthCheck,
    months_to_check,
    open_months,
    persist_month_checks,
)
from orders.services.providers.snelstart_daily_revenue import CASH_KEY
from orders.services.providers.snelstart_invoices import _request
from orders.services.providers.snelstart_setup import ACCOUNTS_KEY, current_setup

RECORD_TYPE = "snelstart_month"
MUTATIONS = "grootboekmutaties"
INVOICES = "verkoopfacturen"
PAGE = 500
MAX_PAGES = 10
VAT = "btw"
_OWN_REVENUE = re.compile(r"^MF\d+$")
_OWN_RECEIPT = re.compile(r"^MFO\d+$")
_ZERO = Decimal("0")


def _dec(value: Any) -> Decimal:
    return Decimal(str(value if value is not None else "0"))


def _euro(value: Decimal) -> str:
    return f"{value:.2f}".replace(".", ",")


def _period(month: date) -> tuple[date, date, str]:
    first = month.replace(day=1)
    last = first.replace(day=monthrange(first.year, first.month)[1])
    after = date.fromordinal(last.toordinal() + 1)
    window = f"ge DateTime'{first.isoformat()}T00:00:00' and {{f}} lt DateTime'{after.isoformat()}T00:00:00'"
    return first, last, window


def _get_all(config: Any, path: str, flt: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for page in range(MAX_PAGES):
        params = {"$filter": flt, "$top": str(PAGE), "$skip": str(page * PAGE)}
        resp = _request(config, "GET", path, params=params)
        if resp.status_code != 200:
            raise AccountingSyncError(f"{path} lezen mislukt ({resp.status_code})")
        batch = resp.json() or []
        rows.extend(batch)
        if len(batch) < PAGE:
            return rows
    raise AccountingSyncError(f"{path}: meer dan {PAGE * MAX_PAGES} regels in één maand")


def _journal_rows(config: Any, journal: str, window: str) -> list[dict[str, Any]]:
    flt = f"Datum {window.format(f='Datum')} and Dagboek/Id eq guid'{journal}'"
    return _get_all(config, MUTATIONS, flt)


def _names(config: Any) -> dict[str, str]:
    accounts = (config.credentials or {}).get(ACCOUNTS_KEY) or []
    return {a["id"]: f"{a.get('code')} {a.get('name')}".strip() for a in accounts if a.get("id")}


def _bucket(key: str, journal: str) -> str:
    """Rekening van een snapshotsleutel: ``gb|<id>|<soort>``, ``btw|...`` of de kas."""
    if key == CASH_KEY:
        return journal
    if key.startswith("gb|"):
        return key.split("|")[1]
    return VAT


def _sent_revenue(
    config: Any, first: date, last: date, journal: str
) -> dict[str, dict[str, Decimal]]:
    """Per eigen boekstuk per rekening wat MadeFlow verstuurde (aangekomen poging, snapshot)."""
    from orders.models import AccountingDelivery, AccountingEntry
    from orders.services.accounting_delivery_state import arrived_delivery, sent_booking
    from orders.services.providers.snelstart_daily_revenue import boekstuk

    admin = str((config.credentials or {}).get("selected_admin_id") or "")
    entries = (
        AccountingEntry.objects.dagomzet()
        .filter(
            tenant=config.tenant,
            booking_date__range=(first, last),
            deliveries__state=AccountingDelivery.STATE_ARRIVED,
        )
        .distinct()
        .prefetch_related("deliveries__started")
        .order_by("source", "sequence")
    )
    sent: dict[str, dict[str, Decimal]] = {}
    for entry in entries:
        delivery = arrived_delivery(entry)
        booked = sent_booking(delivery) if delivery is not None else None
        if delivery is None or delivery.administration != admin or booked is None:
            continue
        per: dict[str, Decimal] = defaultdict(Decimal)
        for key, value in booked[1].items():
            per[_bucket(key, journal)] += value
        sent[boekstuk(entry.source)] = dict(per)
    return sent


def _found_revenue(rows: list[dict[str, Any]], known: set[str]) -> dict[str, dict[str, Decimal]]:
    found: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for row in rows:
        number = str(row.get("boekstuk") or "")
        if not _OWN_REVENUE.match(number):
            continue
        account = str((row.get("grootboek") or {}).get("id") or "")
        found[number][account if account in known else VAT] += _dec(row.get("debet")) - _dec(
            row.get("credit")
        )
    return found


def _compare_revenue(
    check: MonthCheck,
    sent: dict[str, dict[str, Decimal]],
    found: dict[str, dict[str, Decimal]],
    names: dict[str, str],
) -> None:
    for number in sorted(set(sent) | set(found)):
        ours, theirs = sent.get(number) or {}, found.get(number) or {}
        if not theirs:
            check.lines.append(f"Dagomzet {number} staat niet in SnelStart.")
            check.add_deviation(sum((abs(v) for v in ours.values() if v > 0), _ZERO))
            continue
        if not ours:
            check.lines.append(f"{number} staat in SnelStart, maar MadeFlow verstuurde het niet.")
            check.add_deviation(sum((abs(v) for v in theirs.values() if v > 0), _ZERO))
            continue
        for account in sorted(set(ours) | set(theirs)):
            diff = theirs.get(account, _ZERO) - ours.get(account, _ZERO)
            if diff:
                name = "btw" if account == VAT else names.get(account, account)
                check.lines.append(
                    f"Dagomzet {number}, {name}: SnelStart {_euro(theirs.get(account, _ZERO))}, "
                    f"verstuurd {_euro(ours.get(account, _ZERO))}."
                )
                check.add_deviation(diff)


def _check_revenue(config: Any, check: MonthCheck, first: date, last: date, window: str) -> None:
    setup = current_setup(config)
    journal = str(setup.get("revenue_journal") or "")
    if not journal:
        return
    sent = _sent_revenue(config, first, last, journal)
    known = {journal} | {a for per in sent.values() for a in per if a != VAT}
    known |= {str(v) for v in (setup.get("payment_accounts") or {}).values()}
    known |= {str(c.get("revenue_account") or "") for c in (setup.get("vat") or {}).values()}
    found = _found_revenue(_journal_rows(config, journal, window), known)
    _compare_revenue(check, sent, found, _names(config))


def _check_invoices(config: Any, check: MonthCheck, first: date, last: date, window: str) -> None:
    from orders.models import Invoice

    ours = {
        inv.invoice_number: inv.total_incl_vat
        for inv in Invoice.objects.filter(
            tenant=config.tenant,
            invoice_date__range=(first, last),
            accounting_provider="snelstart",
            accounting_sync_status="synced",
        )
    }
    if not ours:
        return
    rows = _get_all(config, INVOICES, f"FactuurDatum {window.format(f='FactuurDatum')}")
    theirs = {str(r.get("factuurnummer") or ""): _dec(r.get("factuurBedrag")) for r in rows}
    for number, total in sorted(ours.items()):
        if number not in theirs:
            check.lines.append(f"Factuur {number} staat niet in SnelStart.")
            check.add_deviation(total)
        elif theirs[number] != total:
            check.lines.append(
                f"Factuur {number}: SnelStart {_euro(theirs[number])}, MadeFlow {_euro(total)}."
            )
            check.add_deviation(theirs[number] - total)


def _check_receipts(config: Any, check: MonthCheck, first: date, last: date, window: str) -> None:
    from orders.models import InvoiceReceipt
    from orders.services.providers.snelstart_payments import boekstuk

    journal = str(current_setup(config).get("receipts_journal") or "")
    ours = {
        boekstuk(r.entry_number): (r.invoice.invoice_number, r.amount)
        for r in InvoiceReceipt.objects.filter(
            tenant_id=config.tenant_id,
            provider="snelstart",
            booked_at__isnull=False,
            money_date__range=(first, last),
        ).select_related("invoice")
    }
    if not journal or not ours:
        return
    found: dict[str, Decimal] = defaultdict(Decimal)
    for row in _journal_rows(config, journal, window):
        number = str(row.get("boekstuk") or "")
        if _OWN_RECEIPT.match(number) and row.get("factuurNummer"):
            found[number] += _dec(row.get("credit")) - _dec(row.get("debet"))
    for number in sorted(set(ours) | set(found)):
        invoice, amount = ours.get(number, ("", _ZERO))
        booked = found.get(number)
        if booked is None:
            check.lines.append(f"Ontvangst {number} op {invoice} staat niet in SnelStart.")
            check.add_deviation(amount)
        elif number not in ours:
            check.lines.append(f"{number} staat in SnelStart, maar MadeFlow boekte het niet.")
            check.add_deviation(booked)
        elif booked != amount:
            check.lines.append(
                f"Ontvangst {number} op {invoice}: SnelStart {_euro(booked)}, "
                f"MadeFlow {_euro(amount)}."
            )
            check.add_deviation(booked - amount)


def check_month(config: Any, month: date) -> MonthCheck:
    """Leg één maand naast SnelStart. Weigert een maand die eindigt vóór de startdatum."""
    first, last, window = _period(month)
    books_from = getattr(config, "books_from", None)
    if books_from is None or last < books_from:
        raise ValueError("Deze maand ligt vóór de startdatum van de koppeling.")
    check = MonthCheck(month=first)
    try:
        _check_revenue(config, check, first, last, window)
        _check_invoices(config, check, first, last, window)
        _check_receipts(config, check, first, last, window)
    except AccountingSyncError as exc:
        return MonthCheck(month=first, status=NOT_RUN, lines=[f"Niet uitgevoerd: {exc}"])
    if check.lines:
        check.status = DIFFERENT
    return check


def run_month_checks(config: Any, today: date) -> list[str]:
    """De nachtelijke eindtoets: vorige en lopende maand, plus maanden met een open verschil."""
    # audit: geen gebruikersactie - nachtelijke eindtoets
    months = sorted(
        set(months_to_check(today, config.books_from)) | set(open_months(config, RECORD_TYPE))
    )
    checks = [check_month(config, m) for m in months]
    persist_month_checks(config.tenant, checks, record_type=RECORD_TYPE, package="SnelStart")
    return [
        f"Eindtoets {c.month:%Y-%m} niet uitgevoerd: {' '.join(c.lines)}"
        for c in checks
        if c.status == NOT_RUN
    ]
