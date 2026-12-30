from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING

from django.db.models import Q, QuerySet
from django.utils import timezone

from announcements.constants import CHANNEL_TO_FIELD, Channel
from announcements.models import Announcement

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import PickupLocation

# Horizon waarbinnen sluitingen worden uitgerekend (dekt de checkout-agenda van 90 dagen).
MAX_BLOCKED_LOOKAHEAD = 120


def blocked_dates_for(
    tenant: Tenant,
    location: PickupLocation | None = None,
    *,
    start: date | None = None,
    end: date | None = None,
) -> dict[date, str]:
    """Geblokkeerde afhaaldatums voor een tenant/locatie, met reden per datum.

    Single source of truth voor "is deze dag dicht", gedeeld door de checkout-API,
    ``is_pickup_date_available`` en de herhaal-cron (COMMIT_7). Een blokkerende
    mededeling (``blocks_orders=True``, actief, periode overlapt [start, end]) telt
    mee als haar ``pickup_locations`` leeg is (alle locaties) of de gegeven locatie
    bevat. ``location=None`` matcht alleen tenant-brede sluitingen (lege
    ``pickup_locations``), zodat een locatie-specifieke sluiting de "alle
    locaties"-weergave niet dichtzet.

    Returns een ``{datum: reden}``-mapping. Reden = ``body`` indien ingevuld, anders
    ``"Gesloten"`` (geldt ook voor stille sluitingen zonder kanaal).
    """
    today = timezone.localdate()
    window_start = start or today
    window_end = end or today + timedelta(days=MAX_BLOCKED_LOOKAHEAD)

    closures = (
        Announcement.objects.filter(
            tenant=tenant,
            is_active=True,
            blocks_orders=True,
            start_date__lte=window_end,
            end_date__gte=window_start,
        )
        .prefetch_related("pickup_locations")
        .order_by("created_at")
    )

    blocked: dict[date, str] = {}
    for closure in closures:
        locations = list(closure.pickup_locations.all())
        applies = not locations or (location is not None and location in locations)
        if not applies:
            continue
        reason = closure.body.strip() or "Gesloten"
        day = max(closure.start_date, window_start)
        last = min(closure.end_date, window_end)
        while day <= last:
            blocked.setdefault(day, reason)
            day += timedelta(days=1)
    return blocked


def active_announcements_for(
    tenant: Tenant,
    channel: Channel,
    on_date: date | None = None,
) -> QuerySet[Announcement]:
    if on_date is None:
        on_date = timezone.localdate()

    channel_field = CHANNEL_TO_FIELD[channel]

    return Announcement.objects.filter(
        tenant=tenant,
        is_active=True,
        start_date__lte=on_date,
        end_date__gte=on_date,
        **{channel_field: True},
    ).order_by("created_at")


def active_announcements_for_location(
    tenant: Tenant,
    channel: Channel,
    location: PickupLocation | None,
    on_date: date | None = None,
) -> QuerySet[Announcement]:
    """Actieve mededelingen voor een mail over een bestelling op ``location``.

    Contract: zelfde filter als ``active_announcements_for``, plus de
    locatieregel van sluitingen: een mededeling zonder ``pickup_locations``
    geldt voor iedereen; een mededeling met locaties alleen voor bestellingen
    op een van die locaties. ``location=None`` (bezorging, factuur zonder
    afhaalpunt) krijgt dus alleen de mededelingen zonder locaties (fail-closed:
    een Salie-tekst lekt niet naar een bezorgklant).
    """
    base = active_announcements_for(tenant, channel, on_date)
    if location is None:
        return base.filter(pickup_locations__isnull=True)
    # Eén join-rij per mededeling: de locatie komt hooguit één keer voor in de M2M,
    # en de NULL-rij bestaat alleen zonder locaties. Dus geen distinct nodig.
    return base.filter(Q(pickup_locations__isnull=True) | Q(pickup_locations=location))


def blocking_period_end_for(
    tenant: Tenant,
    location: PickupLocation | None,
    on_date: date,
) -> date | None:
    """Einddatum van de sluiting die ``on_date`` dekt, of None als die dag open is.

    Tweede uitgang van dezelfde bron als ``blocked_dates_for``, met identieke
    scoping: actief, ``blocks_orders=True``, tenant-gescoped, en de locatie-regel
    "lege ``pickup_locations`` = alle locaties". ``location=None`` matcht dus
    alleen tenant-brede sluitingen, precies zoals de venster-variant.

    Garanties:

    - Dekken meerdere sluitingen ``on_date``, dan komt de VERSTE einddatum terug,
      zodat een caller in een sprong het hele blok passeert.
    - Geen sluiting op die dag geeft ``None``, nooit een lege datum of ``date.max``:
      de caller kan er fail-closed op bouwen.
    - Eigen gerichte query, dus zonder de ``MAX_BLOCKED_LOOKAHEAD``-horizon van
      ``blocked_dates_for``. Een sluiting verder dan die horizon is hier wel
      zichtbaar; doorschuiven komt per definitie voorbij het cron-venster.
    """
    furthest_end: date | None = None
    for closure in _blocking_closures_on(tenant, location, on_date):
        if furthest_end is None or closure.end_date > furthest_end:
            furthest_end = closure.end_date
    return furthest_end


def customer_visible_closure_message_for(
    tenant: Tenant,
    location: PickupLocation | None,
    on_date: date,
) -> str | None:
    """Tekst uit het sluitingsbericht, maar alleen als dat voor klantogen bedoeld is.

    Een blokkerende mededeling mag bewust STIL zijn: ze sluit de dag, maar toont
    niets aan de klant (geen enkel ``show_*``-kanaal aan). ``blocked_dates_for``
    geeft de ``body`` ook dan terug, want die reden is voor de bakker. Die tekst
    zomaar in een klantmail zetten zou een intern briefje naar buiten sturen.

    Garanties:

    - Er komt alleen tekst terug als de sluiting minstens EEN klant-kanaal aan
      heeft staan EN een niet-lege ``body`` heeft.
    - In alle andere gevallen ``None``: geen sluiting, een stille sluiting, of
      een lege body. Fail-closed, zodat de caller kan terugvallen op een
      neutrale standaardzin.
    - Bij meerdere zichtbare sluitingen op dezelfde dag wint de oudste
      (``created_at``), gelijk aan de reden-keuze van ``blocked_dates_for``.
    """
    for closure in _blocking_closures_on(tenant, location, on_date):
        if not any(getattr(closure, field) for field in CHANNEL_TO_FIELD.values()):
            continue
        body = closure.body.strip()
        if body:
            return body
    return None


def _blocking_closures_on(
    tenant: Tenant,
    location: PickupLocation | None,
    on_date: date,
) -> list[Announcement]:
    """Blokkerende mededelingen die ``on_date`` dekken voor deze tenant/locatie.

    Gedeelde kern van ``blocking_period_end_for`` en
    ``customer_visible_closure_message_for``, met dezelfde locatie-regel als
    ``blocked_dates_for``: lege ``pickup_locations`` = alle locaties, en
    ``location=None`` matcht alleen tenant-brede sluitingen. Oplopend op
    ``created_at``, zodat "de eerste" overal hetzelfde betekent.
    """
    closures = (
        Announcement.objects.filter(
            tenant=tenant,
            is_active=True,
            blocks_orders=True,
            start_date__lte=on_date,
            end_date__gte=on_date,
        )
        .prefetch_related("pickup_locations")
        .order_by("created_at")
    )
    matching: list[Announcement] = []
    for closure in closures:
        locations = list(closure.pickup_locations.all())
        if not locations or (location is not None and location in locations):
            matching.append(closure)
    return matching


@dataclass(frozen=True)
class BlockingPeriod:
    """Een blokkerende sluiting als periode; ``location_ids`` leeg = alle afhaalpunten."""

    start: date
    end: date
    location_ids: frozenset[int]

    def geldt_voor(self, location_id: int | None) -> bool:
        """Dezelfde locatie-regel als ``blocked_dates_for``: ``None`` = alleen tenantbreed."""
        return not self.location_ids or (
            location_id is not None and location_id in self.location_ids
        )


def blocking_periods_for(tenant: Tenant, *, vanaf: date) -> list[BlockingPeriod]:
    """Alle blokkerende sluitingen die op of na ``vanaf`` nog lopen, in één query.

    Zelfde scoping als ``blocked_dates_for`` (actief, ``blocks_orders``, tenant), maar
    zonder horizon en zonder locatiefilter: de caller kiest per afhaalpunt met
    ``einde_dicht``. Voor een lijst datums (de klantagenda) zonder query per datum.
    """
    closures = (
        Announcement.objects.filter(
            tenant=tenant, is_active=True, blocks_orders=True, end_date__gte=vanaf
        )
        .prefetch_related("pickup_locations")
        .order_by("start_date", "created_at")
    )
    return [
        BlockingPeriod(
            start=closure.start_date,
            end=closure.end_date,
            location_ids=frozenset(loc.pk for loc in closure.pickup_locations.all()),
        )
        for closure in closures
    ]


def einde_dicht(periodes: list[BlockingPeriod], location_id: int | None, dag: date) -> date | None:
    """Laatste dichte dag van het blok sluitingen dat ``dag`` dekt, of None als ``dag`` open is.

    Aansluitende of overlappende sluitingen tellen als één blok (verste einde wint), net als
    ``blocking_period_end_for`` plus de doorschuif-lus van ``closure_shift``.
    """
    geldend = [p for p in periodes if p.geldt_voor(location_id)]
    einde: date | None = None
    grens = dag
    while True:
        verder = max((p.end for p in geldend if p.start <= grens <= p.end), default=None)
        if verder is None or (einde is not None and verder <= einde):
            return einde
        einde = verder
        grens = verder + timedelta(days=1)
