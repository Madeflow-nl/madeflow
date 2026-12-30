"""Hartslag per tenant: zag het bestelvolume er normaal uit?

Vergelijkt het aantal aangemaakte orders per live tenant met de baseline (mediaan
van dezelfde weekdag, de 4 voorgaande weken). Een kapotte bestelknop -> nul nieuwe
orders -> AFWIJKING.

Twee gebruiken via ``build_heartbeat``:
- **digest (COMMIT_7)**: ``reference_date`` = gisteren, ``as_of=None`` (hele dag).
- **intraday-alarm (COMMIT_8)**: ``reference_date`` = vandaag, ``as_of`` = de huidige
  tijd, zodat je "orders tot nu" vergelijkt met "orders tot dezelfde tijd op de 4
  vorige zelfde-weekdagen". De baseline schaalt zo mee met het dagdeel - een rustige
  ochtend is geen vals alarm.

Eén aggregatie-query over alle live tenants (Tenant + 5 voorwaardelijke Counts,
geen per-tenant loop). ``blocked_dates_for`` wordt ALLEEN voor alarm-kandidaten
aangeroepen (gesloten dag/vakantie op de referentiedag -> geen vals alarm).

Sluitingen/vakanties worden zo gedekt:
- referentiedag dicht -> blocked_dates-check op de kandidaat onderdrukt het alarm;
- een weekdag waarop altijd dicht -> baseline ~0 < MIN_BASELINE -> piept nooit;
- een losse feestdag in de baseline -> de mediaan negeert die uitschieter.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from statistics import median

from django.db.models import Count, Q
from django.db.models.aggregates import Aggregate
from django.utils import timezone

from announcements.services import blocked_dates_for
from core.models import Tenant
from core.services.tenant_filters import LIVE_Q

# Afwijking-drempel (expliciete constanten, ADR-determinisme): gisteren onder 30%
# van de baseline EN de baseline minstens 5 orders/dag (kleine tenants doen niet
# mee, scheelt vals alarm). Baseline = mediaan van de 4 voorgaande zelfde-weekdagen.
DEVIATION_FACTOR = 0.3
MIN_BASELINE = 5
BASELINE_WEEKS = 4
MIN_TENANT_AGE_DAYS = BASELINE_WEEKS * 7  # jonger = nog geen baseline

STATE_NORMAL = "normaal"
STATE_DEVIATION = "afwijking"
STATE_NO_BASELINE = "geen_baseline"


@dataclass
class TenantHeartbeatRow:
    """Hartslag van 1 bakker voor de digest-template / het intraday-alarm."""

    tenant_name: str
    today_count: int
    baseline: int
    state: str
    tenant_id: int = 0

    @property
    def is_deviation(self) -> bool:
        return self.state == STATE_DEVIATION


def _day_count(day: date, as_of: time | None) -> Aggregate:
    """Voorwaardelijke Count van orders aangemaakt op ``day`` (eventueel tot ``as_of``)."""
    if as_of is None:
        return Count("orders", filter=Q(orders__order_date__date=day))
    start = timezone.make_aware(datetime.combine(day, time.min))
    end = timezone.make_aware(datetime.combine(day, as_of))
    return Count("orders", filter=Q(orders__order_date__gte=start, orders__order_date__lt=end))


def build_heartbeat(
    *, reference_date: date | None = None, as_of: time | None = None
) -> list[TenantHeartbeatRow]:
    """Bouw de hartslag-rijen voor alle live tenants in 1 aggregatie-query.

    ``reference_date`` = de te beoordelen dag (default: gisteren, voor de digest).
    ``as_of`` = tijd-cutoff binnen elke dag (None = hele dag; een tijd = tot dan,
    voor het intraday-alarm zodat de baseline naar het dagdeel schaalt).
    """
    reference_date = reference_date or (timezone.localdate() - timedelta(days=1))
    baseline_dates = [reference_date - timedelta(weeks=w) for w in range(1, BASELINE_WEEKS + 1)]

    # tenant-unscoped: operator-digest over alle live tenants (ADR-0008).
    qs = Tenant.objects.filter(LIVE_Q).annotate(
        today_count=_day_count(reference_date, as_of),
        b1=_day_count(baseline_dates[0], as_of),
        b2=_day_count(baseline_dates[1], as_of),
        b3=_day_count(baseline_dates[2], as_of),
        b4=_day_count(baseline_dates[3], as_of),
    )

    rows: list[TenantHeartbeatRow] = []
    young_cutoff = reference_date - timedelta(days=MIN_TENANT_AGE_DAYS)

    for tenant in qs:
        today_count = tenant.today_count
        baseline_values = [tenant.b1, tenant.b2, tenant.b3, tenant.b4]
        baseline = round(median(baseline_values))

        if tenant.created_at.date() > young_cutoff:
            state = STATE_NO_BASELINE
        elif (
            baseline >= MIN_BASELINE
            and today_count < DEVIATION_FACTOR * baseline
            and not _was_closed_on(tenant, reference_date)
        ):
            state = STATE_DEVIATION
        else:
            state = STATE_NORMAL

        rows.append(
            TenantHeartbeatRow(
                tenant_name=tenant.name,
                today_count=today_count,
                baseline=baseline,
                state=state,
                tenant_id=tenant.id,
            )
        )

    return sorted(rows, key=lambda r: r.tenant_name)


def _was_closed_on(tenant: Tenant, day: date) -> bool:
    """Was ``day`` een aangekondigde sluiting/vakantie? (alleen voor kandidaten)."""
    return day in blocked_dates_for(tenant, start=day, end=day)
