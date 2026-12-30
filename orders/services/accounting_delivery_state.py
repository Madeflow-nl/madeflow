"""De staat van een boekingsregel en wat er nog verstuurd moet worden (ADR-0021 regel 4).

Alleen lezen. De staat van een regel volgt uit haar verzendpogingen; wat er herkanst wordt
kiest de lijst, niet het oude statusveld op de dagomzet.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone

from orders.models import AccountingDelivery, AccountingEntry, DailyRevenue

STARTED = AccountingDelivery.STATE_STARTED
ARRIVED = AccountingDelivery.STATE_ARRIVED
REFUSED = AccountingDelivery.STATE_REFUSED
FAILED = AccountingDelivery.STATE_FAILED
UNKNOWN = AccountingDelivery.STATE_UNKNOWN
# De bakker boekt deze regel zelf (ontkoppeld, COMMIT_6d); geen enkel pakket krijgt hem nog.
SELF_BOOKED = AccountingDelivery.STATE_SELF_BOOKED
# Beheer verklaarde de regel met de hand: "aangekomen" met kenmerk, of "mislukt" (opnieuw sturen).
DECLARED = "declared"
# Uitkomsten zonder poging.
NOT_STARTED = "not_started"
BUSY = "busy"
OUT_OF_SCOPE = "out_of_scope"

# Een "gestart" zonder eigen afloop: jonger loopt nog, ouder geldt als "onbekend".
STALE_AFTER = timedelta(minutes=15)

# De rem: zoveel weigeringen door het pakket binnen dit venster houden elke nieuwe poging tegen.
BRAKE_AFTER = 3
BRAKE_WINDOW = timedelta(hours=1)
BRAKE_CODES = ("refused_by_provider", "access_denied")


def _since_resend(rows: list[AccountingDelivery]) -> list[AccountingDelivery]:
    """De pogingen op volgorde, vanaf de laatste verklaring "staat daar niet, opnieuw versturen".

    Wat vóór zo'n verklaring kwam telt niet meer, ook een "aangekomen" niet: beheer heeft
    gezegd dat de boeking niet staat waar hij nu hoort.
    """
    rows.sort(key=lambda r: (r.created_at, r.pk))
    for index in range(len(rows) - 1, -1, -1):
        if rows[index].state == FAILED and rows[index].reason_code == DECLARED:
            return rows[index:]
    return rows


def entry_state(entry: AccountingEntry, before: AccountingDelivery | None = None) -> str:
    """De staat van een regel: leeg (geen poging), of die van haar pogingen.

    Met ``before``: de staat van vóór die poging (alleen de rijen die eerder kwamen).

    "Aangekomen" is een eindstand, ook als er later een rij van een tragere poging bij kwam.
    "Zelf boeken" ook (ontkoppeld): daarna gaat de regel nergens meer heen.
    Loopt er een poging (een "gestart" zonder eigen afloop, jonger dan een kwartier), dan is de
    staat "gestart"; is die ouder, dan "onbekend". Anders telt de laatste afloop.
    """
    rows = list(entry.deliveries.all())
    if before is not None:
        rows = [r for r in rows if r.pk < before.pk]
    rows = _since_resend(rows)
    if any(r.state == ARRIVED for r in rows):
        return ARRIVED
    if any(r.state == SELF_BOOKED for r in rows):
        return SELF_BOOKED
    if not rows:
        return ""
    answered = {r.started_id for r in rows if r.started_id}
    open_starts = [r for r in rows if r.state == STARTED and r.pk not in answered]
    if any(timezone.now() - r.created_at < STALE_AFTER for r in open_starts):
        return STARTED
    last = rows[-1]
    return UNKNOWN if last.state == STARTED else str(last.state)


def arrived_delivery(entry: AccountingEntry) -> AccountingDelivery | None:
    """De aangekomen poging die geldt: de laatste sinds de laatste verklaring "opnieuw"."""
    rows = [r for r in _since_resend(list(entry.deliveries.all())) if r.state == ARRIVED]
    return rows[-1] if rows else None


def brake_on(tenant_id: int, provider: str, administration: str) -> bool:
    """Staat de rem erop voor deze administratie?

    Drie weigeringen door het pakket in het laatste uur (ook een weigering van het opzoeken;
    "andere inhoud" telt niet mee; een weigering bij het opzoeken na "onbekend" wel). Zo blijft de sleutel onder de foutenlimiet van het pakket,
    hoe vaak er ook op de knop wordt gedrukt. Na dat uur kan het weer.
    """
    recent = AccountingDelivery.objects.filter(
        tenant_id=tenant_id,
        provider=provider,
        administration=administration,
        # Ook "onbekend": een weigering bij het opzoeken na "onbekend" blijft "onbekend" (6g).
        state__in=(REFUSED, UNKNOWN),
        reason_code__in=BRAKE_CODES,
        created_at__gt=timezone.now() - BRAKE_WINDOW,
    )
    return bool(recent.count() >= BRAKE_AFTER)


def last_place(
    tenant_id: int, provider: str, administration: str | None = None
) -> tuple[str, str] | None:
    """Administratie en dagboek van de laatste poging (binnen één administratie als die is gegeven)."""
    rows = AccountingDelivery.objects.filter(tenant_id=tenant_id, provider=provider, state=STARTED)
    if administration is not None:
        rows = rows.filter(administration=administration)
    row = rows.order_by("-created_at", "-pk").first()
    return (str(row.administration), str(row.journal)) if row else None


def source_place(tenant_id: int, source: int) -> tuple[str, str] | None:
    """Waar deze bron het laatst heen ging of voor verklaard is: administratie en dagboek."""
    from django.db.models import Q

    row = (
        AccountingDelivery.objects.dagomzet()
        .filter(tenant_id=tenant_id, entry__source=source)
        .filter(Q(state=STARTED) | Q(reason_code=DECLARED))
        .order_by("-created_at", "-pk")
        .first()
    )
    return (str(row.administration), str(row.journal)) if row else None


def moved_sources(tenant_id: int, provider: str, administration: str, journal: str) -> list[int]:
    """De bronnen waarvan de laatste poging of verklaring naar een andere plek ging dan nu.

    Na een wissel door beheer: deze regels staan in de melding tot beheer ze verklaart. Een
    leeg dagboek (de inrichting is nog niet af) vergelijkt alleen de administratie.
    """
    from django.db.models import Q

    places: dict[int, tuple[str, str]] = {}
    rows = (
        AccountingDelivery.objects.dagomzet()
        .filter(tenant_id=tenant_id, provider=provider)
        .filter(Q(state=STARTED) | Q(reason_code=DECLARED))
        .order_by("created_at", "pk")
        .values_list("entry__source", "administration", "journal")
    )
    for source, row_administration, row_journal in rows:
        places[source] = (row_administration, row_journal)
    return sorted(
        source
        for source, (was_administration, was_journal) in places.items()
        if was_administration != administration or (journal and was_journal != journal)
    )


LOCKED_HINT = "Wat al is geboekt zou daar ontbreken. Neem contact op met MadeFlow."


def administration_locked(
    tenant_id: int, provider: str, administration: str, bound: str = ""
) -> str:
    """Waarom deze bakkerij niet naar deze administratie mag wisselen; leeg als het mag.

    Zodra er een poging bestaat ligt de administratie vast: de gebonden administratie, of na
    ontkoppelen die van de laatste poging. Dezelfde administratie opnieuw kiezen mag altijd.
    """
    last = last_place(tenant_id, provider)
    if last is None:
        return ""
    current = bound or last[0]
    if current == administration:
        return ""
    return f"MadeFlow heeft al geboekt in een andere administratie ({current}). {LOCKED_HINT}"


def journal_locked(tenant_id: int, provider: str, administration: str, journal: str) -> str:
    """Waarom het dagboek voor de dagomzet niet mag wisselen; leeg als het mag."""
    last = last_place(tenant_id, provider, administration)
    if last is None or last[1] == journal:
        return ""
    return f"MadeFlow heeft al geboekt in een ander dagboek ({last[1]}). {LOCKED_HINT}"


def waiting_entries(tenant: Any) -> dict[int, tuple[AccountingEntry, str]]:
    """Per bron de geldende, niet ingetrokken regel die niet is aangekomen, met haar staat.

    "Zelf boeken" wacht niet: die regel boekt de bakker zelf (COMMIT_6d).
    """
    current: dict[int, AccountingEntry] = {}
    for entry in (
        AccountingEntry.objects.dagomzet()
        .filter(tenant=tenant)
        .prefetch_related("deliveries")
        .order_by("source", "sequence")
    ):
        current[entry.source] = entry
    # Een dag of correctie op "zelf boeken" wacht ook zonder poging niet (6f): het nachtelijke
    # vangnet zet er wel een regel voor op de lijst.
    self_booked = set(
        DailyRevenue.objects.filter(
            tenant=tenant, pk__in=list(current), accounting_sync_status=SELF_BOOKED
        ).values_list("pk", flat=True)
    )
    waiting: dict[int, tuple[AccountingEntry, str]] = {}
    for source, entry in current.items():
        if source in self_booked:
            continue
        state = "" if entry.withdrawn else entry_state(entry)
        if not entry.withdrawn and state not in (ARRIVED, SELF_BOOKED):
            waiting[source] = (entry, state)
    return waiting


def in_other_package_sources(tenant: Any, sources: list[int]) -> set[int]:
    """Welke van deze dagomzetten staan al in een ander pakket dan het huidige (COMMIT_6b)?

    Die zijn geboekt, alleen niet hier: niet versturen, niet als wachtend melden en niet als
    "zelf boeken" tellen (koude blik 6a-6c). Zonder koppeling: geen.
    """
    from orders.models import AccountingConfig

    config = AccountingConfig.objects.filter(tenant=tenant).first()
    if config is None or not sources:
        return set()
    return set(
        DailyRevenue.objects.filter(tenant=tenant, pk__in=sources)
        .exclude(accounting_provider="")
        .exclude(accounting_provider=config.provider)
        .values_list("pk", flat=True)
    )


def rows_to_deliver(
    tenant: Any, *, include_refused: bool, date_range: tuple[Any, Any] | None = None
) -> list[DailyRevenue]:
    """Wat er nog verstuurd moet worden, gekozen door de lijst en niet door het oude statusveld.

    De geldende, niet ingetrokken regels die niet zijn aangekomen: zonder poging, "mislukt" of
    "onbekend", en alleen als de aanroeper het zegt ook de weigeringen.
    """
    wanted = {"", FAILED, UNKNOWN} | ({REFUSED} if include_refused else set())
    sources = [
        source for source, (_entry, state) in waiting_entries(tenant).items() if state in wanted
    ]
    elsewhere = in_other_package_sources(tenant, sources)
    rows = DailyRevenue.objects.filter(tenant=tenant, pk__in=sources).exclude(pk__in=elsewhere)
    if date_range is not None:
        rows = rows.filter(date__range=date_range)
    return list(rows.order_by("date", "pk"))


def booking_snapshot(booking: Any) -> dict[str, Any]:
    """De boeking zoals verstuurd, als JSON: boekdatum en per sleutel het bedrag als tekst."""
    return {
        "booking_date": booking.booking_date.isoformat(),
        "amounts": {key: f"{value:.2f}" for key, value in sorted(booking.amounts.items())},
        "vat_codes": dict(sorted(getattr(booking, "vat_codes", {}).items())),
        "number": str(getattr(booking, "label", "") or booking.number),
    }


def sent_vat_codes(delivery: AccountingDelivery) -> dict[str, str] | None:
    """Per tarief de btw-code waarmee verstuurd is; ``None`` zonder snapshot."""
    started = delivery if delivery.state == STARTED else delivery.started
    snapshot = started.booking if started is not None else None
    return dict(snapshot.get("vat_codes") or {}) if snapshot else None


def sent_booking(delivery: AccountingDelivery) -> tuple[date, dict[str, Decimal]] | None:
    """Wat er bij deze poging verstuurd is, uit de snapshot op haar rij "gestart".

    ``None`` voor een poging zonder snapshot (met de hand verklaard, of van vóór 26 nov 2026):
    dan vergelijkt de aanroeper met wat de stekker nu uit de regel bouwt.
    """
    started = delivery if delivery.state == STARTED else delivery.started
    snapshot = started.booking if started is not None else None
    if not snapshot:
        return None
    amounts = {key: Decimal(value) for key, value in snapshot["amounts"].items()}
    return date.fromisoformat(snapshot["booking_date"]), amounts
