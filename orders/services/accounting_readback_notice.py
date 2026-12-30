"""Wat het teruglezen vond, voor de bakker zelf: de bel, de balk op de kaart en de mail.

Keuze eigenaar 26 nov 2026: Exact is leidend en de administratie is van de klant. Bevindingen uit
het teruglezen (verwijderd, gewijzigd, nog te verwerken) en een inrichting die later onvolledig
wordt gaan naar de bakker, niet naar MadeFlow-beheer. MadeFlow verandert niets in de
administratie; het meldt alleen.

De stand per regel is de laatste terugleesrij van de geldende aangekomen poging (een rij van een
vorige poging telt niet, zie ``exact_readback``). Zegt de bakker "klopt zo" bij een verwijderde
of gewijzigde rij (keuze eigenaar 26 nov, 1a), dan telt die rij niet meer; een nieuwe rij wel.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse

from core.logging import get_logger
from core.models import AckScope, ReconciliationAck
from core.services.activity_log import log_activity
from orders.models import AccountingDelivery, AccountingReadback
from orders.services.accounting_delivery_state import arrived_delivery
from orders.services.providers.registry import provider_for, uses_contract

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant

logger = get_logger(__name__)

# De bel bij "nog te verwerken" gaat pas als de oudste zo oud is (keuze eigenaar 26 nov, 3a).
UNPROCESSED_ALERT_DAYS = 14

_MONTHS = (
    "januari", "februari", "maart", "april", "mei", "juni",
    "juli", "augustus", "september", "oktober", "november", "december",
)  # fmt: skip


def day_label(day: date) -> str:
    """'12 maart'."""
    return f"{day.day} {_MONTHS[day.month - 1]}"


def _and(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " en " + parts[-1]


def days_label(days: list[date]) -> str:
    """'12 maart', '14 en 15 maart', '1, 2 en 9 maart', '31 maart en 1 april'."""
    months: dict[tuple[int, int], list[str]] = {}
    for day in sorted(set(days)):
        months.setdefault((day.year, day.month), []).append(str(day.day))
    return _and([f"{_and(numbers)} {_MONTHS[m - 1]}" for (_y, m), numbers in months.items()])


@dataclass
class ReadbackState:
    """De laatste stand per regel, ingedeeld voor de bakker."""

    gone: list[AccountingReadback] = field(default_factory=list)
    changed: list[AccountingReadback] = field(default_factory=list)
    open_count: int = 0
    oldest_open: date | None = None


def _content(row: AccountingReadback) -> tuple[Any, ...]:
    """Wat de bakker met "klopt zo" goedkeurt: de inhoud, niet de status open of verwerkt.

    Verwerken in Exact geeft een nieuwe terugleesrij met dezelfde inhoud; die mag niet opnieuw
    melden (koude blik ronde 5). Een andere inhoud wel.
    """
    return (
        row.entry_id,
        row.status == AccountingReadback.STATUS_GONE,
        row.booking_date,
        tuple(sorted((row.amounts or {}).items())),
        tuple(sorted((row.vat or {}).items())),
    )


def _accepted_contents(tenant: Tenant) -> set[tuple[Any, ...]]:
    keys = ReconciliationAck.objects.for_tenant(tenant).filter(scope=AckScope.READBACK)
    ids = [int(k) for k in keys.values_list("key", flat=True) if k.isdigit()]
    rows = AccountingReadback.objects.filter(tenant=tenant, pk__in=ids)
    return {_content(row) for row in rows}


def readback_state(tenant: Tenant) -> ReadbackState:
    """Per regel de laatste terugleesrij die bij de geldende aangekomen poging hoort."""
    latest: dict[int, AccountingReadback] = {}
    rows = AccountingReadback.objects.filter(tenant=tenant).select_related("entry")
    for row in rows.order_by("created_at", "pk"):
        latest[row.entry_id] = row
    accepted = _accepted_contents(tenant)
    state = ReadbackState()
    for row in sorted(latest.values(), key=lambda r: (r.entry.revenue_date, r.entry.source)):
        current = arrived_delivery(row.entry)
        if current is None or row.created_at < current.created_at:
            continue  # geen geldende aankomst, of de rij hoort bij een vorige poging
        if row.status == AccountingReadback.STATUS_GONE:
            if _content(row) not in accepted:
                state.gone.append(row)
            continue
        if not row.matches and _content(row) not in accepted:
            state.changed.append(row)
        if row.status == AccountingReadback.STATUS_OPEN:
            state.open_count += 1
            day = row.booking_date or row.entry.booking_date
            state.oldest_open = day if state.oldest_open is None else min(state.oldest_open, day)
    return state


READBACK_ALERT_TYPES = (
    "accounting_readback_gone",
    "accounting_readback_changed",
    "accounting_unprocessed",
    "accounting_setup_incomplete",
)


def close_readback_alerts(tenant: Tenant) -> int:
    """Sluit de bel uit het teruglezen en de controle; bij ontkoppelen (keuze eigenaar 26 nov, 1a).

    Zonder koppeling leest MadeFlow niets meer terug, dus deze meldingen kloppen niet meer en
    zijn niet weg te klikken. De terugleesrijen blijven bewaard. Ook de bel van de
    Moneybird-controle sluit (koude blik 6h): alleen die controle opent hem weer, en die draait
    alleen bij een Moneybird-koppeling. Geeft het aantal gesloten.
    """
    # audit: geen gebruikersactie - gevolg van ontkoppelen; de view logt accounting_disconnected
    from alerts.models import Alert

    return Alert.objects.filter(
        tenant=tenant,
        alert_type__in=(*READBACK_ALERT_TYPES, "accounting_drift_detected"),
        is_read=False,
    ).update(is_read=True)


def gone_after_arrival(entry: Any, administration: str) -> bool:
    """Is deze regel na aankomst uit déze administratie verwijderd (laatste terugleesrij)?

    Ook als de bakker "klopt zo" zei: dan boekte hij hem waarschijnlijk zelf terug. Verdwenen uit
    een andere administratie (na een wissel) houdt opnieuw versturen naar deze niet tegen.
    """
    current = arrived_delivery(entry)
    if current is None:
        return False
    last = (
        AccountingReadback.objects.filter(tenant=entry.tenant, entry=entry)
        .order_by("created_at", "pk")
        .last()
    )
    return (
        last is not None
        and last.created_at >= current.created_at
        and last.status == AccountingReadback.STATUS_GONE
        and last.administration == administration
    )


def readback_card(config: Any) -> dict[str, Any]:
    """Wat de inrichtkaart boven de stappen toont (mockup COMMIT_14, staten D, H en I)."""
    if not uses_contract(config.provider) or not provider_for(config).capabilities.read_back:
        return {}
    state = readback_state(config.tenant)
    return {
        "readback_open_count": state.open_count,
        "readback_oldest_open": day_label(state.oldest_open) if state.oldest_open else "",
        "readback_gone_count": len(state.gone),
        "readback_gone_days": (
            days_label([r.entry.revenue_date for r in state.gone]) if state.gone else ""
        ),
        "readback_changed_count": len(state.changed),
        "readback_changed_days": (
            days_label([r.entry.revenue_date for r in state.changed]) if state.changed else ""
        ),
        # Welke rijen de bakker ziet; "Klopt zo" geldt alleen voor die (niet voor een nieuwe).
        "readback_gone_rows": ",".join(str(r.pk) for r in state.gone),
        "readback_changed_rows": ",".join(str(r.pk) for r in state.changed),
    }


def accept_readback(
    tenant: Tenant,
    kind: str,
    row_ids: list[int],
    *,
    user: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> int:
    """De bakker zegt "klopt zo" bij verwijderde of gewijzigde boekingen (keuze 26 nov, 1a).

    Alleen rijen die nu bij deze soort op de kaart staan; anders ``ValidationError`` en niets
    vastgelegd (fail-closed). Sluit de bel van die soort als er niets meer van over is. Een latere
    wijziging in Exact geeft een nieuwe rij en meldt dus opnieuw. Geeft het aantal terug.
    """
    from alerts.models import Alert

    state = readback_state(tenant)
    if kind not in ("gone", "changed"):
        raise ValidationError("Onbekende soort melding.")
    current = {row.pk for row in (state.gone if kind == "gone" else state.changed)}
    wanted = set(row_ids)
    if not wanted or not wanted <= current:
        raise ValidationError("Deze melding is intussen veranderd. Bekijk hem opnieuw.")
    with transaction.atomic():
        for pk in sorted(wanted):
            ReconciliationAck.objects.get_or_create(
                tenant=tenant,
                scope=AckScope.READBACK,
                key=str(pk),
                defaults={
                    "accepted_value": 0,
                    "created_by": user if (user and user.is_authenticated) else None,
                },
            )
        if wanted == current:
            Alert.objects.filter(
                tenant=tenant, alert_type=f"accounting_readback_{kind}", is_read=False
            ).update(is_read=True)
        log_activity(
            tenant=tenant,
            actor=user,
            action="boekhouding_klopt_zo",
            target_type="AccountingReadback",
            target_id=min(wanted),
            target_label=f"{len(wanted)} {'verwijderd' if kind == 'gone' else 'gewijzigd'}",
            request=request,
        )
    return len(wanted)


def _coupling_was_running(config: Any) -> bool:
    return AccountingDelivery.objects.filter(
        tenant=config.tenant, provider=config.provider, state=AccountingDelivery.STATE_ARRIVED
    ).exists()


@dataclass(frozen=True)
class Notice:
    """Wat er vannacht nieuw te melden is; leeg betekent: geen mail."""

    gone: list[date]
    changed: list[date]
    open_count: int
    oldest_open: date | None
    setup_missing: list[str]

    @property
    def empty(self) -> bool:
        return not (self.gone or self.changed or self.open_count or self.setup_missing)


def _new_tonight(row: AccountingReadback, since: datetime) -> bool:
    """Is deze bevinding vannacht nieuw? Een rij met dezelfde inhoud als de vorige niet.

    Verwerkt de boekhouder een gewijzigde boeking (open naar verwerkt), dan komt er een nieuwe
    rij met dezelfde inhoud; de mail belooft "eenmalig per bevinding" (koude blik 6i).
    """
    if row.created_at < since:
        return False
    earlier = AccountingReadback.objects.filter(tenant=row.tenant, entry=row.entry, pk__lt=row.pk)
    current = arrived_delivery(row.entry)
    if current is not None:
        earlier = earlier.filter(created_at__gte=current.created_at)
    previous = earlier.order_by("-created_at", "-pk").first()
    return previous is None or _content(previous) != _content(row)


def notify_bakery(config: Any, *, since: datetime, today: date) -> Notice:
    """Zet de bel voor deze bakkerij en geef terug wat er vannacht nieuw is (voor de mail).

    Nieuw: een terugleesrij van vannacht (verwijderd of gewijzigd), of een bel die vannacht pas
    aangaat (nog te verwerken boven de drempel, inrichting onvolledig). Een bevinding die al
    gemeld was komt niet opnieuw, ook niet als alleen de status in het pakket veranderde.
    """
    # audit: geen gebruikersactie - systeemwerk in de nachtketen
    from alerts.services import AlertService

    tenant = config.tenant
    if not uses_contract(config.provider) or not provider_for(config).capabilities.read_back:
        return Notice([], [], 0, None, [])
    state = readback_state(tenant)
    overdue = state.oldest_open is not None and (
        (today - state.oldest_open).days > UNPROCESSED_ALERT_DAYS
    )
    missing = provider_for(config).setup_missing(config) if _coupling_was_running(config) else []
    label = config.get_provider_display()
    link = reverse("core:settings_tab", kwargs={"tab": "boekhouding"})
    opened = AlertService.create_or_update_accounting_readback_alerts(
        tenant,
        provider_label=label,
        link=link,
        gone=[r.entry.revenue_date for r in state.gone],
        changed=[r.entry.revenue_date for r in state.changed],
        unprocessed=(state.open_count, state.oldest_open) if overdue else None,
        setup_missing=missing,
    )
    return Notice(
        gone=[r.entry.revenue_date for r in state.gone if _new_tonight(r, since)],
        changed=[r.entry.revenue_date for r in state.changed if _new_tonight(r, since)],
        open_count=state.open_count if "accounting_unprocessed" in opened else 0,
        oldest_open=state.oldest_open if "accounting_unprocessed" in opened else None,
        setup_missing=missing if "accounting_setup_incomplete" in opened else [],
    )


MAIL_TYPE = "boekhouding_terugles_bakker"


def send_readback_mail(config: Any, notice: Notice, today: date) -> bool:
    """Eén mail aan het meldadres van de bakkerij met wat vannacht nieuw is (keuze 26 nov).

    Niets nieuw, of geen meldadres: geen mail (dat laatste in het log). Eén per bakkerij per
    nacht (idempotent op bakkerij en datum). Geeft terug of er een mail in de wachtrij staat.
    """
    # audit: geen gebruikersactie - systeemwerk in de nachtketen
    from django.db import transaction

    from notifications.email_queue.enqueue import enqueue
    from notifications.services.communication_context import context_voor_queue

    tenant = config.tenant
    recipient = (tenant.notification_email or "").strip()
    if notice.empty:
        return False
    if not recipient:
        logger.warning("boekhouding_terugles_geen_meldadres", tenant=tenant.slug)
        return False
    key = f"boekhouding-terugles:{tenant.pk}:{today.isoformat()}"
    context_ids = {
        "provider": config.get_provider_display(),
        "gone": [d.isoformat() for d in notice.gone],
        "changed": [d.isoformat() for d in notice.changed],
        "open_count": notice.open_count,
        "oldest_open": notice.oldest_open.isoformat() if notice.oldest_open else None,
        "setup_missing": list(notice.setup_missing),
    }

    def _queue() -> None:
        enqueue(
            tenant_id=tenant.pk,
            mail_type=MAIL_TYPE,
            recipient=recipient,
            context_ids=context_ids,
            idempotency_key=key,
            communication_context=context_voor_queue(
                tenant=tenant, event_key=key, recipient=recipient
            ),
        )

    transaction.on_commit(_queue)
    return True
