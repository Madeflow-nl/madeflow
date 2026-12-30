"""Ontkoppelen van het boekhoudpakket, met "zelf boeken" voor wat nog openstond (COMMIT_6d).

Keuze eigenaar 26 nov 2026 (1a). Wat bij het ontkoppelen nog niet in het pakket staat, boekt
MadeFlow niet meer: niet in dit pakket en niet in een later pakket. Per dag op de boekingenlijst
komt een eindstand "zelf boeken" in de pogingentabel met de naam van wie ontkoppelde (alleen
toevoegen); dagomzet en factuur krijgen de status ``self_booked``, die geen verzendpad oppakt.

Niet onder "zelf boeken": wat al in een ander pakket staat (geboekt, alleen niet hier), wat al
een kenmerk in het pakket heeft, en wat deze koppeling nooit zou boeken: van vóór de startdatum
(of de ingangsdatum van de lijst) en facturen bij een pakket dat geen facturen boekt (6f, 2a).
Wat al verstuurd is blijft in het pakket staan.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import Q, QuerySet

from core.exceptions import AccountingSyncError
from core.services.activity_log import log_activity
from orders.models import (
    AccountingConfig,
    AccountingDelivery,
    AccountingEntry,
    DailyRevenue,
    Invoice,
)
from orders.services.accounting_delivery_state import (
    ARRIVED,
    DECLARED,
    FAILED,
    STARTED,
    UNKNOWN,
    entry_state,
    source_place,
)
from orders.services.accounting_scope import SELF_BOOKED

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant

# Wat MadeFlow nog zou boeken: wachtend of mislukt. "skipped" boekt de bakker al zelf.
OPEN_STATUSES = ("pending", "failed", "failed_permanent")
BUSY_MESSAGE = "Er loopt nog een verzending naar het pakket; probeer het over een kwartier opnieuw."
UNKNOWN_MESSAGE = (
    "Van een verzending naar het boekhoudpakket weet MadeFlow nog niet of hij is aangekomen."
)


class UnknownDelivery(AccountingSyncError):
    """Ontkoppelen geweigerd: een verzending is "onbekend" (keuze eigenaar 27 nov, 1a).

    Hij kan in het pakket staan. Als "zelf boeken" zou de bakker hem dan dubbel boeken. Pas een
    poging die hem opzoekt lost dat op: de knop bij Rapportage, of de nachtrun als die
    verstuurt (6g). ``day`` is de omzetdag, waarop de knop zijn periode kiest.
    """

    def __init__(self, message: str, day: date) -> None:
        super().__init__(message)
        self.day = day


# Zoveel boekingen noemt de bevestiging bij naam; de rest als "en nog N".
LISTED = 5


@dataclass(frozen=True)
class PendingItem:
    """Eén boeking die bij ontkoppelen nog niet in het pakket staat."""

    # "invoice", "day", "correction", of een betaling: "payment_invoice" of "payment_day" (6l)
    kind: str
    day: date
    number: str = ""


@dataclass(frozen=True)
class UnknownItem:
    """Een dag waarvan MadeFlow niet weet of hij in het pakket staat."""

    source: int  # de dagomzet
    kind: str  # "day" of "correction"
    day: date
    # Waaraan de bakker hem in het pakket herkent: er zijn meer boekingen met dezelfde
    # omschrijving op een dag (een per ophaalpunt, een per correctie). Koude blik 6h.
    number: str = ""  # het boekstuknummer zoals het pakket het toont
    amount: Decimal = Decimal("0")
    location: str = ""
    # De laatste poging die de bakker zag; een antwoord geldt alleen voor die poging.
    attempt: int = 0


@dataclass
class PendingSummary:
    """Wat er bij ontkoppelen openstaat, voor de bevestiging (deel E van de mockup)."""

    provider_label: str
    # Exact kiest zelf het boekstuknummer; daar vindt de bakker een boeking op het kenmerk
    # ([MF 12]) in de omschrijving, niet op een nummer van MadeFlow (koude blik 7 dec 2026).
    by_mark: bool = False
    items: list[PendingItem] = field(default_factory=list)
    readback_gone: int = 0
    readback_changed: int = 0
    readback_open: int = 0
    busy: bool = False
    # Dagen waarvan de verzending "onbekend" is; de bakker zegt per dag wat hij ziet (6h, 1a).
    unknown_items: list[UnknownItem] = field(default_factory=list)

    @property
    def unknown(self) -> bool:
        return bool(self.unknown_items)

    @property
    def unknown_day(self) -> date | None:
        """De vroegste omzetdag met een "onbekende" verzending."""
        return min((item.day for item in self.unknown_items), default=None)

    @property
    def readback_any(self) -> bool:
        return bool(self.readback_gone or self.readback_changed or self.readback_open)

    @property
    def listed(self) -> list[PendingItem]:
        return self.items[:LISTED]

    @property
    def more(self) -> int:
        """Hoeveel er niet bij naam genoemd worden."""
        return max(0, len(self.items) - LISTED)


def _open(queryset: QuerySet[Any], config: AccountingConfig) -> QuerySet[Any]:
    """Nog niet in het pakket: open status, geen kenmerk, niet in een ander pakket."""
    other = ~Q(accounting_provider="") & ~Q(accounting_provider=config.provider)
    return queryset.filter(
        tenant=config.tenant, accounting_sync_status__in=OPEN_STATUSES, accounting_external_id=""
    ).exclude(other)


def _days_from(config: AccountingConfig) -> date | None:
    """Vanaf welke dag deze koppeling dagomzet boekt (keuze eigenaar 27 nov, 2a).

    De startdatum; verstuurt het pakket vanaf de boekingenlijst, dan ook niet vóór de
    ingangsdatum van de lijst. Daarvoor bleef een dag op wachtend staan zonder dat deze
    koppeling hem ooit zou boeken (bijvoorbeeld van vóór het koppelen).
    """
    from orders.services.accounting_sync import sends_from_list

    bounds = [config.books_from]
    if sends_from_list(config):
        bounds.append(config.list_from)
    present = [bound for bound in bounds if bound is not None]
    return max(present) if present else None


def _not_started(config: AccountingConfig) -> bool:
    """Boekt deze koppeling nog niets omdat de startdatum nog niet gekozen is? (koude blik 6g)

    Exact en SnelStart versturen pas met een startdatum (hun ``setup_missing``); tot dan valt
    er niets onder "zelf boeken". Moneybird boekt zonder startdatum alles.
    """
    from orders.services.accounting_scope import list_follows_start

    return config.books_from is None and list_follows_start(config)


def _books_invoices(config: AccountingConfig) -> bool:
    """Boekt deze koppeling facturen? Exact nog niet: daar bleef elke factuur op wachtend."""
    from orders.services.providers.registry import provider_for, uses_contract

    return not uses_contract(config.provider) or provider_for(config).capabilities.invoices


def _open_days(config: AccountingConfig) -> QuerySet[Any]:
    """Op boekdatum, net als de koppeling zelf: een correctie op een oude dag boekt vandaag."""
    days: QuerySet[Any] = _open(DailyRevenue.objects.filter(tenant=config.tenant), config)
    if _not_started(config):
        return days.none()
    start = _days_from(config)
    if start is not None:
        days = days.filter(
            Q(booking_date__gte=start) | Q(booking_date__isnull=True, date__gte=start)
        )
    return days.order_by("date", "pk")


def _open_invoices(config: AccountingConfig) -> QuerySet[Any]:
    from orders.models import Invoice

    invoices: QuerySet[Any] = Invoice.objects.filter(tenant=config.tenant)
    if _not_started(config) or not _books_invoices(config):
        return invoices.none()
    invoices = _open(invoices, config)
    if config.books_from is not None:
        invoices = invoices.filter(invoice_date__gte=config.books_from)
    return invoices.order_by("invoice_date", "pk")


def _current_entries(tenant: Tenant, sources: list[int]) -> dict[int, AccountingEntry]:
    """Per bron de geldende regel (hoogste volgnummer), niet ingetrokken."""
    current: dict[int, AccountingEntry] = {}
    rows = AccountingEntry.objects.dagomzet().filter(tenant=tenant, source__in=sources)
    for entry in rows.prefetch_related("deliveries").order_by("source", "sequence"):
        current[entry.source] = entry
    return {source: entry for source, entry in current.items() if not entry.withdrawn}


def _readback(summary: PendingSummary, tenant: Tenant, config: AccountingConfig) -> None:
    """Wat het teruglezen nog open had; de bel sluit bij ontkoppelen (6a), dit blijft zichtbaar."""
    from orders.services.accounting_readback_notice import readback_state
    from orders.services.providers.registry import provider_for, uses_contract

    if not uses_contract(config.provider) or not provider_for(config).capabilities.read_back:
        # Leest dit pakket niet terug, dan zijn open rijen van een vorig pakket (koude blik 6i).
        return
    state = readback_state(tenant)
    summary.readback_gone = len(state.gone)
    summary.readback_changed = len(state.changed)
    summary.readback_open = state.open_count


def _unknown_rows(days: list[Any], entries: dict[int, AccountingEntry]) -> list[Any]:
    """De dagen waarvan de verzending "onbekend" is."""
    return [row for row in days if row.pk in entries and entry_state(entries[row.pk]) == UNKNOWN]


def _last_attempt(entry: AccountingEntry) -> int:
    """De laatste rij in de pogingentabel van deze regel (id), of 0."""
    return max((row.pk for row in entry.deliveries.all()), default=0)


def _unknown_item(row: Any, entry: AccountingEntry, *, by_mark: bool) -> UnknownItem:
    """Een "onbekende" dag met wat de bakker nodig heeft om hem in het pakket te vinden."""
    starts = [r for r in entry.deliveries.all() if r.state == STARTED and r.booking]
    number = str(starts[-1].booking.get("number") or "") if starts else ""
    # Exact: het kenmerk in de omschrijving is [MF <dagomzet>] (exact_daily_revenue.marker).
    fallback = f"[MF {row.pk}]" if by_mark else str(row.pk)
    return UnknownItem(
        source=row.pk,
        kind="correction" if row.is_correction else "day",
        day=row.date,
        number=number or fallback,
        amount=row.total_incl_vat,
        location=row.location.name if row.location_id else "",
        attempt=_last_attempt(entry),
    )


def pending_summary(tenant: Tenant) -> PendingSummary | None:
    """Wat er nog niet in het pakket staat als de bakker nu ontkoppelt. Alleen lezen.

    ``None`` zonder koppeling. ``busy``: er loopt een verzending; ontkoppelen wacht daarop.
    """
    config = AccountingConfig.objects.filter(tenant=tenant).first()
    if config is None:
        return None
    summary = PendingSummary(
        provider_label=str(config.get_provider_display()), by_mark=config.provider == "exact"
    )
    days = list(_open_days(config))
    entries = _current_entries(tenant, [row.pk for row in days])
    states = {entry_state(entry) for entry in entries.values()}
    summary.busy = STARTED in states
    unknown = _unknown_rows(days, entries)
    summary.unknown_items = [
        _unknown_item(row, entries[row.pk], by_mark=summary.by_mark) for row in unknown
    ]
    for invoice in _open_invoices(config):
        summary.items.append(PendingItem("invoice", invoice.invoice_date, invoice.invoice_number))
    # Een "onbekende" dag staat apart: of hij "zelf boeken" wordt, hangt af van wat de bakker ziet.
    for row in (row for row in days if row not in unknown):
        summary.items.append(PendingItem("correction" if row.is_correction else "day", row.date))
    summary.items += payment_items(tenant, ("failed", "failed_permanent"))
    summary.items.sort(key=lambda item: (item.day, item.kind != "invoice", item.number))
    _readback(summary, tenant, config)
    return summary


@dataclass(frozen=True)
class _Who:
    actor: Any
    name: str


def _declare_seen(
    config: AccountingConfig, entry: AccountingEntry, row: Any, present: bool, who: _Who
) -> None:
    """Wat de bakker in het pakket zag, met zijn naam in de pogingentabel (keuze 27 nov, 1a).

    "Staat erin": aangekomen (zonder kenmerk; dat ziet de bakker niet) en de dag geldt als
    geboekt in dit pakket. "Staat er niet in": de "onbekend" vervalt en de dag gaat daarna
    gewoon mee naar "zelf boeken".
    """
    place = source_place(config.tenant_id, row.pk) or ("", "")
    seen = "staat in het pakket" if present else "staat niet in het pakket"
    AccountingDelivery.objects.create(
        tenant=config.tenant,
        entry=entry,
        provider=config.provider,
        administration=place[0],
        journal=place[1],
        state=ARRIVED if present else FAILED,
        reason_code=DECLARED,
        reason=f"Bij ontkoppelen gezien door {who.name}: {seen}.",
        origin="disconnect",
        actor=who.actor,
    )
    if present:
        row.mark_synced("", provider=config.provider)


def _settle_unknown(
    config: AccountingConfig,
    days: list[Any],
    entries: dict[int, AccountingEntry],
    seen: dict[int, tuple[int, bool]],
    who: _Who,
) -> tuple[list[Any], int]:
    """Verwerk wat de bakker zag; geeft de dagen die nog naar "zelf boeken" gaan en hoeveel hij zag.

    Weigert (``UnknownDelivery``) zolang voor een "onbekende" dag geen antwoord is, of het
    antwoord bij een eerdere poging hoort dan de laatste (koude blik 6h: is er intussen
    opnieuw verstuurd, dan kan hij er nu wel staan; de bakker kijkt opnieuw).
    """
    unknown = _unknown_rows(days, entries)
    missing = [
        row
        for row in unknown
        if row.pk not in seen or seen[row.pk][0] != _last_attempt(entries[row.pk])
    ]
    if missing:
        raise UnknownDelivery(UNKNOWN_MESSAGE, min(row.date for row in missing))
    for row in unknown:
        _declare_seen(config, entries[row.pk], row, seen[row.pk][1], who)
    present = {row.pk for row in unknown if seen[row.pk][1]}
    return [row for row in days if row.pk not in present], len(unknown)


def _mark_self_booked(
    config: AccountingConfig, who: _Who, seen: dict[int, tuple[int, bool]]
) -> tuple[int, int, int]:
    """Zet wat openstaat op "zelf boeken"; geeft (dagen, facturen, gezien). In een transactie."""
    # Op slot in id-volgorde, net als het maken van een factuur: geen deadlock (koude blik 6g).
    days = list(_open_days(config).order_by("pk").select_for_update())
    entries = _current_entries(config.tenant, [row.pk for row in days])
    states = {entry_state(entry) for entry in entries.values()}
    if STARTED in states:
        raise AccountingSyncError(BUSY_MESSAGE)
    days, settled = _settle_unknown(config, days, entries, seen, who)
    left = {row.pk for row in days}
    entries = {pk: entry for pk, entry in entries.items() if pk in left}
    for entry in entries.values():
        AccountingDelivery.objects.create(
            tenant=config.tenant,
            entry=entry,
            provider=config.provider,
            state=AccountingDelivery.STATE_SELF_BOOKED,
            reason=f"Zelf boeken: ontkoppeld door {who.name}.",
            origin="disconnect",
            actor=who.actor,
        )
    DailyRevenue.objects.filter(tenant=config.tenant, pk__in=[row.pk for row in days]).update(
        accounting_sync_status=SELF_BOOKED
    )
    invoices = _open_invoices(config).update(accounting_sync_status=SELF_BOOKED)
    return len(days), invoices, settled


def payment_items(tenant: Tenant, statuses: tuple[str, ...]) -> list[PendingItem]:
    """Betaalregistraties met deze status, per factuur en per dag (koude blik 6k, keuze 3a).

    Bij ontkoppelen worden de mislukte "zelf boeken"; zonder lijst wist de bakker niet welke.
    """
    items = [
        PendingItem("payment_invoice", inv.invoice_date, inv.invoice_number)
        for inv in Invoice.objects.filter(tenant=tenant, accounting_payment_status__in=statuses)
    ]
    rows = DailyRevenue.objects.filter(tenant=tenant, accounting_payment_status__in=statuses)
    return items + [PendingItem("payment_day", row.date) for row in rows]


def _payments_self_booked(tenant: Tenant) -> int:
    """Mislukte betaalregistraties worden "zelf boeken" (koude blik 6j, keuze eigenaar 28 nov, 3a).

    Zonder koppeling probeert niets ze nog, dus de bel bleef voorgoed staan. Ook na opnieuw
    koppelen niet meer: de bakker heeft ze dan mogelijk zelf geregistreerd. Geeft het aantal.
    """
    failed = ("failed", "failed_permanent")
    invoices = Invoice.objects.filter(tenant=tenant, accounting_payment_status__in=failed)
    days = DailyRevenue.objects.filter(tenant=tenant, accounting_payment_status__in=failed)
    return int(invoices.update(accounting_payment_status=SELF_BOOKED)) + int(
        days.update(accounting_payment_status=SELF_BOOKED)
    )


# Wat ontkoppelen per pakket laat staan: bij Exact de gebonden administratie en de keuzes van de
# inrichtkaart. Koppelt de bakker dezelfde administratie opnieuw, dan staat de kaart er nog
# (``exact_connect._bind``); een andere administratie wist ze daar alsnog. Tokens gaan altijd weg.
KEPT_ON_DISCONNECT: dict[str, tuple[str, ...]] = {
    "exact": (
        "division_bound",
        "exact_setup",
        "exact_journals",
        "exact_vat_codes",
        "ledger_accounts",
        "ledger_accounts_mapping",
    ),
}


def _kept(config: AccountingConfig) -> dict[str, Any]:
    keys = KEPT_ON_DISCONNECT.get(config.provider, ())
    creds = config.credentials or {}
    return {key: creds[key] for key in keys if key in creds}


def has_live_keys(config: AccountingConfig) -> bool:
    """Staan er nog sleutels van een koppeling, buiten wat ontkoppelen bewust laat staan?"""
    kept = KEPT_ON_DISCONNECT.get(config.provider, ())
    return any(key not in kept for key in (config.credentials or {}))


def _clear(config: AccountingConfig) -> None:
    """Sleutels, webhook-token en startdatum weg; de inrichting blijft (zie KEPT_ON_DISCONNECT)."""
    from orders.services.exact_token_chain import release as release_exact_tokens

    # Exact: maak los van de gedeelde tokenketen; de laatste gebruiker wist de tokens.
    release_exact_tokens(config)
    config.is_active = False
    # Een volgende koppeling begint schoon; wie dan koppelt zet het slot zelf.
    config.approval_pending = False
    config.credentials = _kept(config)
    config.last_error = ""
    # Webhook-token clearen zodat een re-koppel een verse registratie krijgt
    # (anders skipt de idempotentie-check in register_moneybird_paid_webhook).
    config.webhook_token = ""
    # De startdatum hoort bij deze koppeling; een volgend pakket krijgt zijn eigen startdatum.
    config.books_from = None
    config.save(
        update_fields=[
            "is_active",
            "approval_pending",
            "credentials",
            "last_error",
            "webhook_token",
            "books_from",
            "updated_at",
        ]
    )


def release_failed_coupling(config: AccountingConfig) -> None:
    """Een koppeling door de boekhouder die halverwege mislukte: sleutels en slot weg (V6).

    Geen ``disconnect``: er is nooit iets verstuurd, en wachtende facturen moeten blijven wachten
    in plaats van op "zelf boeken" te gaan.
    """
    # audit: geen gebruikersactie - opruimen na een mislukte koppeling; die is al gelogd
    with transaction.atomic():
        locked = (
            AccountingConfig.objects.select_for_update()
            .filter(pk=config.pk, tenant=config.tenant_id)
            .first()
        )
        if locked is not None and locked.approval_pending:
            _clear(locked)


def _actor_name(actor: Any) -> str:
    full = actor.get_full_name() if hasattr(actor, "get_full_name") else ""
    return str(full or getattr(actor, "username", "") or "onbekend")


def disconnect(
    tenant: Tenant,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
    *,
    seen: dict[int, tuple[int, bool]] | None = None,
) -> dict[str, int]:
    """Ontkoppel het pakket; wat nog openstaat wordt "zelf boeken". Een tweede keer is een no-op.

    ``seen``: per "onbekende" dagomzet de poging die de bakker zag en wat hij in het pakket zag
    (``True`` = staat erin);
    zonder antwoord voor elke "onbekende" dag weigert het ontkoppelen (keuze eigenaar 27 nov, 1a).

    Weigert (``AccountingSyncError``) zolang er een verzending loopt: die kan nog aankomen, en
    dan zou de bakker hem zelf én MadeFlow hem boeken. Ook (``UnknownDelivery``) zolang van een
    verzending niet bekend is of hij aankwam en de bakker niet zei wat hij zag (6f, 6h). Open boekingen worden niet alsnog
    verstuurd. Geeft de tellingen terug die ook in het activiteitenlog staan.
    """
    from alerts.services import AlertService
    from orders.services.accounting_connection_notice import close_broken
    from orders.services.accounting_readback_notice import close_readback_alerts
    from orders.services.accounting_reconnect_gap import close_gap_alert

    nothing = {"dagen": 0, "facturen": 0, "betalingen": 0, "gezien": 0, "meldingen_gesloten": 0}
    with transaction.atomic():
        # Op slot: een dubbelklik of tweede tabblad wacht hier en ziet daarna "al ontkoppeld".
        config = AccountingConfig.objects.select_for_update().filter(tenant=tenant).first()
        if config is None or not (config.is_active or has_live_keys(config)):
            # Al ontkoppeld: een tweede klik doet niets, ook zonder startdatum (koude blik 6f).
            return nothing
        who = _Who(actor, _actor_name(actor))
        from_accountant = config.approval_pending
        days, invoices, settled = _mark_self_booked(config, who, seen or {})
        payments = _payments_self_booked(tenant)
        _clear(config)
        if from_accountant:
            # Niet de juiste administratie: de code mag hem niet meteen opnieuw koppelen (V6).
            from orders.services.setup_wizard.invite import revoke_invites

            revoke_invites(tenant=tenant, actor=actor, request=request)
    # De bel uit het teruglezen sluit: zonder koppeling sluit niets hem nog (keuze 26 nov, 1a).
    # De factuur- en betaalbellen tellen opnieuw: wat mislukte staat nu op "zelf boeken", en
    # zonder koppeling telt de nacht ze niet meer (koude blik 6i en 6j).
    AlertService.create_or_update_sync_alert(tenant)
    AlertService.create_or_update_payment_alert(tenant)
    AlertService.create_or_update_daily_revenue_sync_alert(tenant)
    counts = {
        "dagen": days,
        "facturen": invoices,
        "betalingen": payments,
        "gezien": settled,
        "meldingen_gesloten": close_readback_alerts(tenant)
        + close_gap_alert(tenant)
        + close_broken(tenant),
    }
    log_activity(
        tenant=tenant,
        actor=actor,
        action="accounting_disconnected",
        target_type="AccountingConfig",
        target_id=config.pk,
        target_label=config.get_provider_display(),
        changes=counts,
        request=request,
    )
    return counts
