"""Eindtoets per maand voor Exact Online: de boekingenlijst naast het kasboek in Exact.

Leest de regels van het kasboek over één boekperiode (``financialtransaction/TransactionLines``,
filter op dagboek, boekjaar en periode). Dat is preciezer dan ``ReportingBalance``: daarin tellen
ook boekingen van anderen op dezelfde rekening mee. In het kasboek boekt ook de boekhouder zelf
(kasuitgaven); alleen regels met het kenmerk van een dagomzet (``[MF <id>]``) tellen. Kastellingen
(``[MFK``) en ontvangsten (``[MFO``) staan niet op de boekingenlijst en tellen niet.

Vorm van een kasboeking in ``TransactionLines`` (proef 7 dec 2026): bij elke regel zet Exact een
tegenregel op de kasrekening; die tellen niet. Een regel met een inclusief-code komt als omzet
exclusief met het btw-bedrag van Exact ernaast, plus een losse btw-regel met de code maar zonder
btw-bedrag; die telt niet nog eens. De bedragen staan er als grootboekbedrag (debet plus), dus
omgekeerd aan de kasboeking zoals MadeFlow hem verstuurt (de kas in plus).

Drie uitkomsten per maand:
- per rekening en btw-code het bedrag inclusief: lijst tegenover Exact, op de cent;
- per tarief de btw: wat MadeFlow per bon rekende tegenover wat Exact rekende (ADR-0021 regel 5:
  het verschil is afronding en wordt geteld, niet weggepoetst);
- hoeveel boekingen in Exact nog open staan: die tellen pas mee in de aangifte na verwerken.

Alleen lezen, niets corrigeren. Exact onbereikbaar of geen toegang: "niet uitgevoerd".
"""

from __future__ import annotations

import re
from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.db.models import Q

from core.exceptions import AccountingSyncError
from orders.models import AccountingDelivery, AccountingEntry, DailyRevenue
from orders.services.accounting_delivery_state import (
    arrived_delivery,
    sent_booking,
    sent_vat_codes,
)
from orders.services.accounting_list_report_delivery import waiting_to_report
from orders.services.providers import exact_client as client
from orders.services.providers import exact_daily_revenue as revenue
from orders.services.providers.exact_setup import current_setup, rate_key

LINES = "financialtransaction/TransactionLines"
OK = "klopt"
DIFFERENT = "verschil"
NOT_RUN = "niet uitgevoerd"
_ZERO = Decimal("0")
_OPEN = 20
# Het kenmerk van een dagomzet; niet dat van een kastelling ([MFK) of ontvangst ([MFO).
_REVENUE_MARK = re.compile(r"\[MF \d+\]")
# Btw per code per maand: tot hier is het afronden per bon tegenover het dagtotaal; daarboven een
# verschil (keuze eigenaar 26 nov 2026, 2a).
VAT_TOLERANCE = Decimal("1.00")


@dataclass
class MonthCheck:
    """De uitkomst van één maand; ``lines`` zegt per verschil bedrag en mogelijke oorzaak.

    ``deviation`` is de afwijking in totaal (som van de verschillen, zonder teken): het bedrag
    waarmee de bakker een verschil verklaart. ``None`` als er iets is dat niet te verklaren
    valt (een dagomzet die niet aankwam, of geen stand om mee te vergelijken).
    """

    month: date
    status: str = OK
    lines: list[str] = field(default_factory=list)
    open_entries: int = 0
    deviation: Decimal | None = _ZERO

    def add_deviation(self, amount: Decimal) -> None:
        if self.deviation is not None:
            self.deviation += abs(amount)


def _euro(value: Decimal) -> str:
    return f"{value:.2f}".replace(".", ",")


def _arrived_deliveries(
    config: Any, division: str, first: date, last: date
) -> dict[int, AccountingDelivery]:
    """Per bron de geldende aangekomen poging naar deze administratie, boekdatum in de maand."""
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
    found: dict[int, AccountingDelivery] = {}
    for entry in entries:
        delivery = arrived_delivery(entry)
        if delivery is not None and delivery.administration == division:
            found[entry.source] = delivery
    return found


def _not_arrived(config: Any, first: date, last: date) -> int:
    """Dagomzetten van de maand die niet in Exact staan, geteld zoals de nachtelijke melding.

    Geldende regels die niet zijn aangekomen (zonder de nuldagen, ``out_of_scope``), plus
    dagomzetten vanaf de ingangsdatum die geen regel hebben (bijvoorbeeld een betaalwijze buiten
    de boekgroepen).
    """
    waiting = sum(
        1
        for entry, _state in waiting_to_report(config.tenant).values()
        if first <= entry.booking_date <= last
    )
    with_entry = set(
        AccountingEntry.objects.dagomzet()
        .filter(tenant=config.tenant)
        .values_list("source", flat=True)
    )
    list_from = getattr(config, "list_from", None) or first
    rows = DailyRevenue.objects.filter(tenant=config.tenant).filter(
        Q(booking_date__range=(first, last))
        | Q(booking_date__isnull=True, date__range=(first, last))
    )
    without = sum(
        1 for row in rows if row.pk not in with_entry and row.effective_booking_date >= list_from
    )
    return waiting + without


def _expected(
    config: Any, deliveries: list[AccountingDelivery], check: MonthCheck
) -> tuple[dict[str, Decimal], dict[str, Decimal], dict[str, set[str]]]:
    """Per sleutel het verstuurde bedrag, per btw-code de btw van MadeFlow, en de tarieven per code.

    Bedrag en btw-code komen uit de snapshot van de poging; zonder snapshot uit wat de stekker
    nu bouwt en de huidige inrichting; lukt dat niet, dan een regel en "verschil", niet de
    hele toets stil.
    """
    current = {
        rate: str(choice.get("vat_code") or "")
        for rate, choice in (current_setup(config).get("vat") or {}).items()
    }
    amounts: dict[str, Decimal] = defaultdict(Decimal)
    vat: dict[str, Decimal] = defaultdict(Decimal)
    rates: dict[str, set[str]] = defaultdict(set)
    for delivery in deliveries:
        sent = sent_booking(delivery)
        try:
            booked = sent[1] if sent else revenue.build_list_booking(config, delivery.entry).amounts
        except AccountingSyncError as exc:
            check.status = DIFFERENT
            check.deviation = None
            check.lines.append(
                f"Dagomzet {delivery.entry.source}: geen verstuurde stand om mee te vergelijken "
                f"({exc})."
            )
            continue
        for key, value in booked.items():
            amounts[key] += value
        codes = sent_vat_codes(delivery) or current
        for line in (delivery.entry.content or {}).get("lines") or []:
            rate = rate_key(line["rate"])
            code = codes.get(rate, "")
            vat[code] -= Decimal(str(line["vat"]))
            rates[code].add(rate)
    return amounts, vat, rates


def _in_exact(
    rows: list[dict[str, Any]], kas: str
) -> tuple[dict[str, Decimal], dict[str, Decimal], int]:
    """Per rekening en btw-code het bedrag inclusief (teken van de kasboeking), per btw-code de
    btw (grootboekteken, zoals ``_expected``), en het aantal open eigen boekingen."""
    amounts: dict[str, Decimal] = defaultdict(Decimal)
    vat: dict[str, Decimal] = defaultdict(Decimal)
    open_ids: set[str] = set()
    for row in rows:
        if not _REVENUE_MARK.search(str(row.get("Description") or "")):
            continue  # handboeking, kastelling of ontvangst: geen dagomzet
        if int(row.get("Status") or 0) == _OPEN:
            open_ids.add(str(row.get("EntryID") or ""))
        account = str(row.get("GLAccount") or "")
        code = str(row.get("VATCode") or "").strip()
        if account.lower() == kas.lower():
            continue  # tegenregel op de kas: daar staat het contante geld, dat geen regel heeft
        no_vat = row.get("AmountVATFC") is None
        if code and no_vat and code != revenue.NO_VAT_CODE:
            continue  # de losse btw-regel; het bedrag staat al naast de omzetregel
        # Code 0 "geen btw" (verkochte cadeaubon) heeft geen btw-bedrag en geen losse btw-regel
        # (proef Proefadministratie 7 dec 2026): de regel zelf telt mee, zonder btw.
        line_vat = Decimal(str(row.get("AmountVATFC") or "0"))
        amounts[f"{account}|{code}"] -= Decimal(str(row.get("AmountFC") or "0")) + line_vat
        if code and not no_vat:
            vat[code] += line_vat
    return amounts, vat, len(open_ids)


def _kas(config: Any, journal: str) -> str:
    """De rekening van het kasboek, rechtstreeks uit Exact. Ook het bewijs dat lezen werkt."""
    rows = client.get_rows(
        config, f"{revenue.JOURNALS}?$select=Code,GLAccount&$filter=Code eq '{journal}'"
    )
    kas = str((rows[0] if rows else {}).get("GLAccount") or "")
    if not kas:
        raise AccountingSyncError(
            f"dagboek {journal} is niet te lezen of heeft geen rekening; controleer de rechten"
        )
    return kas


def _names(rows: list[dict[str, Any]]) -> dict[str, str]:
    return {str(r.get("GLAccount") or ""): str(r.get("GLAccountCode") or "").strip() for r in rows}


def _compare_amounts(
    check: MonthCheck, ours: dict[str, Decimal], theirs: dict[str, Decimal], names: dict[str, str]
) -> None:
    for key in sorted(set(ours) | set(theirs)):
        mine, exact = ours.get(key, _ZERO), theirs.get(key, _ZERO)
        if mine == exact:
            continue
        account, code = key.split("|")
        label = names.get(account) or account
        cause = (
            "een boeking die MadeFlow niet kent, of met de hand gewijzigd in Exact"
            if key not in ours
            else "een boeking ontbreekt in Exact of is daar gewijzigd; zie de teruglees-melding"
        )
        check.status = DIFFERENT
        check.add_deviation(exact - mine)
        check.lines.append(
            f"Rekening {label}{f' btw-code {code}' if code else ''}: MadeFlow {_euro(mine)}, "
            f"Exact {_euro(exact)}, verschil {_euro(exact - mine)}; mogelijke oorzaak: {cause}."
        )


def _compare_vat(
    check: MonthCheck,
    ours: dict[str, Decimal],
    theirs: dict[str, Decimal],
    rates: dict[str, set[str]],
) -> None:
    """Per btw-code waarmee verstuurd is: btw van MadeFlow tegenover die van Exact."""
    for code in sorted(set(ours) | set(theirs)):
        mine, exact = ours.get(code, _ZERO), theirs.get(code, _ZERO)
        if not code:
            if mine != 0:
                check.status = DIFFERENT
                check.lines.append(f"Btw zonder btw-code: MadeFlow {_euro(-mine)}, niet in Exact.")
            continue
        pct = ", ".join(f"{(Decimal(r) * 100).normalize():f}%" for r in sorted(rates.get(code, ())))
        label = f"Btw {pct} (code {code})" if pct else f"Btw code {code} (niet van MadeFlow)"
        note = "" if mine == exact else "; afronden per bon tegenover over het dagtotaal"
        if abs(mine - exact) > VAT_TOLERANCE:
            # Meer dan afronden: btw met de hand aangepast in Exact, of een ander percentage
            # achter de code (keuze eigenaar 26 nov, 2a).
            check.status = DIFFERENT
            check.add_deviation(mine - exact)
            note = (
                "; meer dan afronden: btw met de hand aangepast in Exact, of een ander "
                "percentage achter de btw-code"
            )
        check.lines.append(
            f"{label}: MadeFlow {_euro(-mine)}, Exact {_euro(-exact)}, "
            f"verschil {_euro(mine - exact)}{note}."
        )


def check_month(config: Any, month: date) -> MonthCheck:
    """Leg één maand naast Exact. Weigert een maand die eindigt vóór de startdatum."""
    first = month.replace(day=1)
    last = first.replace(day=monthrange(first.year, first.month)[1])
    books_from = getattr(config, "books_from", None)
    if books_from is None or last < books_from:
        raise ValueError("Deze maand ligt vóór de startdatum van de koppeling.")
    check = MonthCheck(month=first)
    try:
        division = client.get_division(config)
        journal = str(current_setup(config).get("revenue_journal") or "")
        deliveries = _arrived_deliveries(config, division, first, last)
        ours, our_vat, rates = _expected(config, list(deliveries.values()), check)
        kas = _kas(config, revenue._journal(journal))
        rows = client.get_rows(
            config,
            f"{LINES}?$select=EntryID,GLAccount,GLAccountCode,AmountFC,AmountVATFC,VATCode,Status,"
            f"Description&$filter=JournalCode eq '{revenue._journal(journal)}' and FinancialYear eq "
            f"{first.year} and FinancialPeriod eq {first.month}",
        )
    except AccountingSyncError as exc:
        return MonthCheck(month=first, status=NOT_RUN, lines=[f"Niet uitgevoerd: {exc}"])
    theirs, their_vat, check.open_entries = _in_exact(rows, kas)
    missing = _not_arrived(config, first, last)
    if missing:
        check.status = DIFFERENT
        check.deviation = None
        check.lines.append(f"{missing} dagomzetten van deze maand zijn niet aangekomen.")
    _compare_amounts(check, ours, theirs, _names(rows))
    _compare_vat(check, our_vat, their_vat, rates)
    if check.open_entries:
        check.lines.append(
            f"{check.open_entries} boeking staat in Exact nog open; hij telt pas mee in de "
            "btw-aangifte als hij verwerkt is."
            if check.open_entries == 1
            else f"{check.open_entries} boekingen staan in Exact nog open; ze tellen pas mee in "
            "de btw-aangifte als ze verwerkt zijn."
        )
    return check


def months_to_check(today: date, books_from: date | None) -> list[date]:
    """Vorige en lopende maand, niet vóór de startdatum (keuze eigenaar 26 nov)."""
    if books_from is None:
        return []
    current = today.replace(day=1)
    previous = (current - timedelta(days=1)).replace(day=1)
    return [m for m in (previous, current) if m >= books_from.replace(day=1)]


_STATUS = {OK: "ok", DIFFERENT: "amount_mismatch", NOT_RUN: "unchecked"}


def persist_month_checks(
    tenant: Any,
    checks: list[MonthCheck],
    *,
    record_type: str = "exact_month",
    package: str = "Exact",
) -> None:
    """Sla de uitkomst op als bevinding voor de controlepagina (upsert per maand).

    Ook voor SnelStart (``record_type="snelstart_month"``): zelfde vorm, eigen soort.

    Zelfde opslag als de Moneybird-eindtoets. Een mislukte toets wist nooit een eerder
    gevonden verschil: dan krijgt dat verschil er de reden bij.
    """
    # audit: geen gebruikersactie - nachtelijke eindtoets
    from django.utils import timezone

    from orders.models import AccountingDriftFinding
    from orders.services.accounting_readback_notice import _MONTHS

    now = timezone.now()
    for check in checks:
        record_id = check.month.year * 100 + check.month.month
        detail = " ".join(check.lines) or "Alles klopt."
        explainable = check.status == DIFFERENT and check.deviation is not None
        if check.status == NOT_RUN:
            previous = AccountingDriftFinding.objects.filter(
                tenant=tenant, record_type=record_type, record_id=record_id
            ).first()
            if previous is not None and previous.status == "amount_mismatch":
                base = previous.detail.split(" Laatste controle mislukt:")[0]
                previous.detail = f"{base} Laatste controle mislukt: {detail}"
                previous.checked_at = now
                previous.save(update_fields=["detail", "checked_at"])
                continue
        AccountingDriftFinding.objects.update_or_create(
            tenant=tenant,
            record_type=record_type,
            record_id=record_id,
            defaults={
                "record_date": check.month,
                "label": f"eindtoets {package} {_MONTHS[check.month.month - 1]} {check.month.year}",
                "status": _STATUS[check.status],
                # Bij een verklaarbaar verschil: de afwijking in totaal (verwacht 0), zodat de
                # verklaring vervalt zodra de afwijking verandert (ack_value_for).
                "expected_total": _ZERO if explainable else None,
                "booked_total": check.deviation if explainable else None,
                "detail": detail,
                "checked_at": now,
            },
        )


def open_months(config: Any, record_type: str = "exact_month") -> list[date]:
    """Maanden met een open verschil of "niet uitgevoerd": blijven getoetst tot ze kloppen.

    Zo blijft een maand buiten het venster niet voorgoed op zijn laatste uitkomst staan (zoals
    de Moneybird-eindtoets, commit 554e458aa). Niet vóór de startdatum.
    """
    from orders.models import AccountingDriftFinding

    if config.books_from is None:
        return []
    start = config.books_from.replace(day=1)
    rows = AccountingDriftFinding.objects.filter(
        tenant=config.tenant,
        record_type=record_type,
        status__in=("amount_mismatch", "unchecked"),
    )
    return [row.record_date for row in rows if row.record_date >= start]


def run_month_checks(config: Any, today: date) -> list[str]:
    """De nachtelijke eindtoets: vorige en lopende maand, plus maanden met een open verschil.

    Geeft regels voor de beheermail.
    """
    # audit: geen gebruikersactie - nachtelijke eindtoets
    months = sorted(set(months_to_check(today, config.books_from)) | set(open_months(config)))
    checks = [check_month(config, m) for m in months]
    persist_month_checks(config.tenant, checks)
    return [
        f"Eindtoets {c.month:%Y-%m} niet uitgevoerd: {' '.join(c.lines)}"
        for c in checks
        if c.status == NOT_RUN
    ]
