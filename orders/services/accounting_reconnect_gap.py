"""Opnieuw koppelen met hetzelfde pakket: de dagen van tussendoor wachten op de bakker (COMMIT_6k).

Keuze eigenaar 29 nov 2026 (4a, en 1a: wachten tot de bakker kiest). MadeFlow maakt elke nacht
de dagomzet, ook zonder koppeling. Koppelt de bakker hetzelfde pakket opnieuw, dan komt de
startdatum terug en zou de nachtrun de dagen van toen het ontkoppeld was alsnog sturen. Heeft de
boekhouder die intussen met de hand geboekt, dan staan ze dubbel. Daarom wachten die dagen tot de
bakker kiest: "stuur ze" of "die boekt mijn boekhouder zelf" (dan "zelf boeken", zoals bij
ontkoppelen). De grens staat in de sleutels van de koppeling: ontkoppelen wist hem mee.

Geldt voor elk pakket (koude blik 6k, keuze 2a): Exact zet de grens bij het binden van dezelfde
administratie, Moneybird en SnelStart bij het opnieuw aanzetten na ontkoppelen. "Zelf" blijft
staan voor de dagen van tussendoor die pas na de keuze ontstaan (de nachtrun maakt gisteren pas
om 22:30; koude blik 6k, keuze 1a).
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import Q, QuerySet
from django.urls import reverse
from django.utils import timezone

from core.services.activity_log import log_activity
from orders.models import AccountingConfig, AccountingDelivery, AccountingEntry, DailyRevenue
from orders.services.accounting_scope import SELF_BOOKED

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

# In de sleutels van de koppeling: dagen met een boekdatum vóór deze dag wachten op de bakker.
GAP_KEY = "tussendoor_tot"
# Na "die boekt mijn boekhouder zelf": tot welke dag, en wie koos. Ook voor late dagen.
SELF_KEY = "tussendoor_zelf"
ALERT_TYPE = "accounting_reconnect_gap"
_OPEN = ("pending", "failed", "failed_permanent")


def _until(config: AccountingConfig) -> date | None:
    value = (config.credentials or {}).get(GAP_KEY)
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _days(config: AccountingConfig, until: date) -> QuerySet[DailyRevenue]:
    """Nog niet in het pakket, binnen de koppeling (vanaf de startdatum) en vóór ``until``."""
    other = ~Q(accounting_provider="") & ~Q(accounting_provider=config.provider)
    rows = DailyRevenue.objects.filter(
        tenant=config.tenant, accounting_sync_status__in=_OPEN, accounting_external_id=""
    ).exclude(other)
    before = Q(booking_date__lt=until) | Q(booking_date__isnull=True, date__lt=until)
    rows = rows.filter(before)
    if config.books_from is not None:
        start = config.books_from
        rows = rows.filter(
            Q(booking_date__gte=start) | Q(booking_date__isnull=True, date__gte=start)
        )
    return rows


def gap_days(config: AccountingConfig | None) -> QuerySet[DailyRevenue]:
    """De dagen die op de keuze van de bakker wachten; leeg zonder openstaande keuze."""
    until = _until(config) if config is not None else None
    if config is None or until is None:
        return DailyRevenue.objects.none()
    return _days(config, until)


def gap_card(config: AccountingConfig) -> dict[str, Any]:
    """Wat de balk op de inrichtkaart toont: aantal, vijf dagen bij naam, de rest als aantal."""
    days = list(gap_days(config).select_related("location").order_by("date", "pk"))
    if not days:
        return {}
    listed = [
        {
            "day": row.effective_booking_date,
            "amount": row.total_incl_vat,
            "location": row.location.name if row.location is not None else "",
        }
        for row in days[:5]
    ]
    return {"gap_count": len(days), "gap_listed": listed, "gap_more": max(0, len(days) - 5)}


def waits_for_choice(config: AccountingConfig, row: DailyRevenue) -> bool:
    """Wacht deze dag op de keuze van de bakker? De verzenddeur vraagt het vóór elke poging."""
    until = _until(config)
    return until is not None and row.effective_booking_date < until


def reconnecting(config: AccountingConfig, keep: tuple[str, ...] = ()) -> bool:
    """Wordt dit pakket opnieuw aangezet na ontkoppelen (Moneybird, SnelStart)?

    Ontkoppelen zet hem uit en wist alle sleutels (``keep``: sleutels van het koppelen zelf).
    Een eerste koppeling telt niet: daar is nooit iets geboekt of op "zelf boeken" gezet.
    Opnieuw inloggen terwijl hij aan staat, of na een verlopen sleutel, ook niet.
    """
    if config.pk is None or config.is_active:
        return False
    if any(key not in keep for key in (config.credentials or {})):
        return False
    return (
        config.list_from is not None
        or DailyRevenue.objects.filter(
            tenant=config.tenant, accounting_sync_status__in=("synced", SELF_BOOKED)
        ).exists()
    )


def mark_gap(
    config: AccountingConfig,
    creds: dict[str, Any],
    *,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    request: HttpRequest | None = None,
) -> None:
    """Bij opnieuw koppelen: zet de grens als er dagen van tussendoor zijn, en de bel.

    De aanroeper heeft de startdatum net teruggezet en slaat ``config`` op. Het opnieuw
    koppelen met de grens komt met de naam in het activiteitenlog (koude blik 6k).
    """
    from alerts.models import Alert

    today = timezone.localdate()
    count = _days(config, today).count()
    if not count:
        creds.pop(GAP_KEY, None)
        return
    creds[GAP_KEY] = today.isoformat()
    creds.pop(SELF_KEY, None)
    label = config.get_provider_display()
    close_gap_alert(config.tenant)
    Alert.objects.create(
        tenant=config.tenant,
        alert_type=ALERT_TYPE,
        title=f"{count} {'dag wacht' if count == 1 else 'dagen wachten'} op jouw keuze",
        message=(
            f"Dagomzet van toen {label} ontkoppeld was. Kies op Instellingen > Boekhouding "
            "of MadeFlow ze stuurt."
        ),
        link=reverse("core:settings_tab", kwargs={"tab": "boekhouding"}),
    )
    log_activity(
        tenant=config.tenant,
        actor=actor,
        action="accounting_reconnect_gap_marked",
        target_type="AccountingConfig",
        target_id=config.pk,
        target_label=label,
        changes={"dagen": count, "tot": today.isoformat()},
        request=request,
    )


def close_gap_alert(tenant: Any) -> int:
    """Sluit de bel "wachten op jouw keuze" (bij een nieuwe grens, de keuze of ontkoppelen)."""
    # audit: geen gebruikersactie - gevolg van koppelen, kiezen of ontkoppelen; die loggen zelf
    from alerts.models import Alert

    return Alert.objects.filter(tenant=tenant, alert_type=ALERT_TYPE, is_read=False).update(
        is_read=True
    )


def late_self_book(config: AccountingConfig, row: DailyRevenue) -> bool:
    """Een dag van tussendoor die pas na de keuze "zelf" ontstond: ook "zelf boeken".

    De verzenddeur en de oude tak vragen het vóór elke poging. ``True``: niet versturen.
    """
    from orders.services.accounting_scope import in_scope

    chosen = (config.credentials or {}).get(SELF_KEY) or {}
    try:
        until = date.fromisoformat(str(chosen.get("tot") or ""))
    except ValueError:
        return False
    day = row.effective_booking_date
    if day >= until or not in_scope(config, day) or row.accounting_external_id:
        return False
    _self_book(config, [row], chosen.get("actor"), str(chosen.get("door") or "onbekend"))
    return True


def _self_book(
    config: AccountingConfig, days: list[DailyRevenue], actor_id: int | None, name: str
) -> None:
    """Zelfde eindstand als bij ontkoppelen: een rij "zelf boeken" met de naam, en de status."""
    entries: dict[int, AccountingEntry] = {}
    rows = AccountingEntry.objects.dagomzet().filter(
        tenant=config.tenant, source__in=[d.pk for d in days]
    )
    for entry in rows.order_by("source", "sequence"):
        entries[entry.source] = entry
    for entry in entries.values():
        if entry.withdrawn:
            continue
        AccountingDelivery.objects.create(
            tenant=config.tenant,
            entry=entry,
            provider=config.provider,
            state=AccountingDelivery.STATE_SELF_BOOKED,
            reason=f"Zelf boeken: dag van tussendoor, gekozen door {name}.",
            origin="button",  # de knop van de bakker; de reden zegt welke
            actor_id=actor_id,
        )
    DailyRevenue.objects.filter(tenant=config.tenant, pk__in=[d.pk for d in days]).update(
        accounting_sync_status=SELF_BOOKED
    )


def choose_gap(
    tenant: Any,
    *,
    send: bool,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> int:
    """De keuze van de bakker: ``send`` stuurt de dagen, anders worden ze "zelf boeken".

    Zonder openstaande keuze een no-op (0). Geeft het aantal dagen terug.
    """
    from orders.services.accounting_disconnect import _actor_name

    with transaction.atomic():
        config = AccountingConfig.objects.select_for_update().filter(tenant=tenant).first()
        until = _until(config) if config is not None else None
        if config is None or until is None:
            return 0
        days = list(_days(config, until).order_by("pk").select_for_update())
        creds = dict(config.credentials or {})
        creds.pop(GAP_KEY, None)
        if not send:
            name = _actor_name(actor)
            actor_id = getattr(actor, "pk", None)
            _self_book(config, days, actor_id, name)
            creds[SELF_KEY] = {"tot": until.isoformat(), "door": name, "actor": actor_id}
        config.credentials = creds
        config.save(update_fields=["credentials", "updated_at"])
        close_gap_alert(tenant)
        log_activity(
            tenant=tenant,
            actor=actor,
            action="accounting_reconnect_gap_chosen",
            target_type="AccountingConfig",
            target_id=config.pk,
            target_label=config.get_provider_display(),
            changes={"keuze": "sturen" if send else "zelf boeken", "dagen": len(days)},
            request=request,
        )
    return len(days)
