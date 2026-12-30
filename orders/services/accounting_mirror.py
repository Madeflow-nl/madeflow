"""Boekhoudspiegel: een echte dag van een bron-bakkerij als boeking van een ander pakket.

PLAN_BOEKHOUD_SPIEGEL COMMIT_2. De bron (Korenschoof, Moneybird) is gecontroleerd: het
teruglezen uit Moneybird gaf voor elke gesyncte dag "ok". De spiegel:

1. zet de bron-dag om met dezelfde functie als de boekingenlijst (``_fields_from_row``), dus
   geen tweede omzetting die eigen fouten kan maken;
2. laat de stekker van het doelpakket de boeking bouwen (``build_list_booking``), precies zoals in
   productie, maar voor de testadministratie (``target``);
3. rekent die boeking terug naar omzet en btw per tarief en geld per betaalwijze, met de inrichting
   van het doel omgekeerd, en legt dat naast ``vat_breakdown`` en ``payment_breakdown`` van de
   bron. Dat is een andere weg dan de bouwer zelf neemt, zodat een fout in de bouwer opvalt.

Geen aanroep naar een pakket en niets opgeslagen. Boeken in de testadministratie doet het command
(COMMIT_3). Nu alleen voor SnelStart; Exact volgt op dezelfde vorm.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from core.exceptions import AccountingSyncError
from orders.services.accounting_entries import (
    FIELD_VERSION,
    GROUP_FOR_METHOD,
    EntryContentError,
    _fields_from_row,
)

KLOPT = "klopt"
VERSCHIL = "verschil"
NIET_TE_BOEKEN = "niet te boeken"
_ZERO = Decimal("0")
_CENT = Decimal("0.01")
_PCT = {"0.0900": "9%", "0.2100": "21%", "0.0000": "0%"}
Compared = tuple[str, Decimal, Decimal]


@dataclass
class MirrorDay:
    source: int
    revenue_date: date
    booking_date: date
    status: str = KLOPT
    lines: list[str] = field(default_factory=list)
    compared: list[Compared] = field(default_factory=list)
    vat: dict[str, Decimal] = field(default_factory=dict)

    @property
    def vat_period(self) -> str:
        return f"{self.booking_date:%Y-%m}"


def _rate(value: Any) -> str:
    return str(Decimal(str(value)).quantize(Decimal("0.0001")))


def _source_side(row: Any) -> dict[str, Decimal]:
    """Wat de bron-dag zegt: omzet en btw per tarief, geld per betaalwijze (incl. rembours)."""
    side: dict[str, Decimal] = defaultdict(Decimal)
    for item in row.vat_breakdown or []:
        pct = _PCT.get(_rate(item["rate"]), _rate(item["rate"]))
        side[f"omzet {pct}"] += Decimal(str(item["base"]))
        if pct != "0%":
            side[f"btw {pct}"] += Decimal(str(item["amount"]))
    for item in row.payment_breakdown or []:
        method = str(item["method"])
        side[GROUP_FOR_METHOD.get(method, method)] += Decimal(str(item["amount"]))
    return side


def _snelstart_side(config: Any, amounts: dict[str, Decimal]) -> dict[str, Decimal]:
    """De SnelStart-boeking teruggerekend met de inrichting omgekeerd (credit is omzet)."""
    from orders.services.providers import snelstart_setup as ss
    from orders.services.providers.snelstart_daily_revenue import CASH_KEY

    setup = ss.current_setup(config)
    rate_of = {
        str(choice.get("revenue_account") or ""): _PCT.get(rate, rate)
        for rate, choice in (setup.get("vat") or {}).items()
    }
    role_of = {str(acc): role for role, acc in (setup.get("payment_accounts") or {}).items()}
    kind_pct = {kind: _PCT.get(rate, rate) for rate, kind in ss.VAT_KIND_FOR_RATE.items()}
    side: dict[str, Decimal] = defaultdict(Decimal)
    for key, value in amounts.items():
        if key == CASH_KEY:
            side[ss.CASH_GROUP] += value
            continue
        part = key.split("|")
        if part[0] == "btw":
            side[f"btw {kind_pct.get(part[2], part[2])}"] += -value
        elif part[1] == str(setup.get("kasla_tussen") or ""):  # contant uit een andere la
            side[ss.CASH_GROUP] += value
        elif part[1] in role_of:  # betaalrekening (pin, online, ...): debet is geld
            side[role_of[part[1]]] += value
        else:
            side[f"omzet {rate_of.get(part[1], 'rekening ' + part[1][:8])}"] += -value
    return side


def mirror_day(target: Any, row: Any) -> MirrorDay:
    """Een bron-dag als boeking van het doelpakket, naast de bron gelegd. Geen aanroep."""
    from orders.services.providers.registry import provider_for

    result = MirrorDay(
        source=row.pk, revenue_date=row.date, booking_date=row.effective_booking_date
    )
    try:
        fields = _fields_from_row(row, FIELD_VERSION)
        entry = SimpleNamespace(
            tenant_id=target.tenant_id,
            source=row.pk,
            **{k: fields[k] for k in ("kind", "revenue_date", "booking_date", "content")},
        )
        booking = provider_for(target).build_list_booking(target, entry)
    except (AccountingSyncError, EntryContentError) as exc:
        result.status = NIET_TE_BOEKEN
        result.lines.append(str(exc))
        return result
    ours = _snelstart_side(target, booking.amounts)
    theirs = _source_side(row)
    for key in sorted(set(ours) | set(theirs)):
        a, b = theirs.get(key, _ZERO).quantize(_CENT), ours.get(key, _ZERO).quantize(_CENT)
        result.compared.append((key, a, b))
        if a != b:
            result.status = VERSCHIL
            result.lines.append(f"{key}: bron {a}, pakket {b}")
    result.vat = {k[4:]: v for k, v in ours.items() if k.startswith("btw ")}
    return result


@dataclass
class MirrorMonth:
    month: date
    days: list[MirrorDay] = field(default_factory=list)

    @property
    def counts(self) -> dict[str, int]:
        found: dict[str, int] = defaultdict(int)
        for day in self.days:
            found[day.status] += 1
        return dict(found)

    @property
    def vat_by_period(self) -> dict[str, dict[str, Decimal]]:
        """Btw per boekperiode en tarief van de dagen die te boeken zijn (rubriek 1a/1b)."""
        out: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
        for day in self.days:
            if day.status == NIET_TE_BOEKEN:
                continue
            for pct, value in day.vat.items():
                out[day.vat_period][pct] += value
        return {k: dict(v) for k, v in out.items()}


def mirror_month(target: Any, source_tenant: Any, month: date) -> MirrorMonth:
    """Alle dagomzetten van de bron in deze maand (omzetdag), gespiegeld."""
    from orders.models import DailyRevenue

    first = month.replace(day=1)
    rows = DailyRevenue.objects.filter(
        tenant=source_tenant, date__year=first.year, date__month=first.month
    ).order_by("date", "id")
    return MirrorMonth(month=first, days=[mirror_day(target, row) for row in rows])
