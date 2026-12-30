"""Aanbod voor een vaste bestelling op de publieke bevestigingspagina."""

from __future__ import annotations

from django.db.models import Q
from django.utils import translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from accounts.models import CustomerAccount
from core.models import Tenant
from orders.models import Order
from recurring_orders.models import (
    INTENT_STATUS_ACTIVATED,
    INTENT_STATUS_AWAITING_ACTIVATION,
    INTENT_STATUS_EXPIRED,
    INTENT_STATUS_PENDING,
    INTENT_STATUS_REJECTED,
    OrderSchedule,
    RecurringCheckoutIntent,
)


def build_confirmation_recurring_context(
    *,
    tenant: Tenant,
    order: Order,
    account: CustomerAccount | None,
    create_account_url: str,
) -> dict[str, object]:
    """Toon uitsluitend tenant- en accountgebonden serverstatus.

    Alleen het actieve account van de eigenaar mag herhaalgegevens zien. Voor
    gasten en andere accounts is er precies één uitzondering: een wens met
    activatieplicht (vaste bestelling als gast) toont zijn stand zonder accountstatus,
    en verbergt de losse accountuitnodiging. Wacht die wens nog op de klik in de mail,
    dan zet ``confirmation_recurring_mail_step`` die stap bovenaan de pagina (met het
    e-mailadres dat de klant zelf invoerde, dat de pagina al toont) en blijft de kaart
    onderaan weg.
    Verder stopt het pad vóór iedere schedulelookup; de trackingtoken alleen geeft
    dus geen herhaalstatus van een account prijs.
    """
    del create_account_url
    context = _empty_context()
    if not _is_pickup_template(order):
        return context
    # Eén lookup: een wens met activatieplicht toont het neutrale gastblok, voor iedereen.
    intent: RecurringCheckoutIntent | None = (
        RecurringCheckoutIntent.objects.for_tenant(tenant)
        .select_related("activated_schedule")
        .filter(source_order=order)
        .first()
    )
    if intent is not None and intent.requires_activation:
        return _guest_context(context, intent, order)
    if account is None or not _account_owns_order(account, tenant, order):
        return context

    if intent is not None and intent.customer_id == account.customer_id:
        context["confirmation_recurring_show"] = True
        if intent.status == INTENT_STATUS_PENDING:
            context["confirmation_recurring_pending"] = True
            return context
        if intent.status == INTENT_STATUS_REJECTED:
            # Afgewezen ná betaling (geen dag kon meer, keuze 1a 5 okt): de bestelling gaat
            # door en de bakker neemt contact op; niet "de betaling is niet afgerond".
            from recurring_orders.services.checkout_activation import _order_is_settled

            if _order_is_settled(intent):
                context["confirmation_recurring_niet_gestart"] = True
            else:
                context["confirmation_recurring_rejected"] = True
            return context
        if intent.status == INTENT_STATUS_ACTIVATED and intent.activated_schedule is not None:
            _apply_schedule_status(context, intent.activated_schedule)
            return context
        context["confirmation_recurring_show"] = False
        return context

    # Legacy orders van vóór de duurzame intentie kunnen al een schedule hebben.
    existing_schedule = _existing_schedule(tenant, order)
    if existing_schedule is None:
        return context
    context["confirmation_recurring_show"] = True
    _apply_schedule_status(context, existing_schedule)
    return context


def _guest_context(
    context: dict[str, object], intent: RecurringCheckoutIntent, order: Order
) -> dict[str, object]:
    """Neutrale stand van een vaste bestelling als gast (docs/features/vaste-bestelling-als-gast.md)."""
    from notifications.context.guest_activation import deadline_text
    from recurring_orders.services.mandate_overview import format_date_nl

    staat = {
        INTENT_STATUS_PENDING: "pending",
        INTENT_STATUS_AWAITING_ACTIVATION: "awaiting",
        INTENT_STATUS_ACTIVATED: "activated",
        INTENT_STATUS_EXPIRED: "expired",
        INTENT_STATUS_REJECTED: "rejected",
    }.get(intent.status, "")
    # Dag en uiterste moment in de paginataal (81T012); NL ongewijzigd ("vrijdag").
    taal = translation.get_language() or "nl"
    dag = ""
    if order.pickup_date and taal.startswith("nl"):
        dag = format_date_nl(order.pickup_date).split()[0]
    elif order.pickup_date:
        dag = str(date_format(order.pickup_date, "l"))
    # Wacht de wens nog op de klik in de mail, dan staat die stap bovenaan de pagina
    # (in plaats van de gewone mailmelding) en valt de kaart onderaan weg.
    mail_step = staat in ("pending", "awaiting")
    context.update(
        {
            "confirmation_recurring_show": bool(staat) and not mail_step,
            "confirmation_recurring_mail_step": mail_step,
            "confirmation_recurring_guest_state": staat,
            "confirmation_recurring_deadline": deadline_text(intent.activation_expires_at, taal),
            "confirmation_recurring_day": dag,
            "confirmation_hide_account_prompt": True,
        }
    )
    return context


def _empty_context() -> dict[str, object]:
    return {
        "confirmation_recurring_guest_state": "",
        "confirmation_recurring_mail_step": False,
        "confirmation_hide_account_prompt": False,
        "confirmation_recurring_show": False,
        "confirmation_recurring_pending": False,
        "confirmation_recurring_rejected": False,
        "confirmation_recurring_niet_gestart": False,
        "confirmation_recurring_already_active": False,
        "confirmation_recurring_awaiting_confirmation": False,
        "confirmation_recurring_active_return_text": "",
    }


def _is_pickup_template(order: Order) -> bool:
    return (
        order.fulfilment_type == "pickup"
        and order.customer_id is not None
        and order.pickup_date is not None
        and order.pickup_location_id is not None
    )


def _existing_schedule(tenant: Tenant, order: Order) -> OrderSchedule | None:
    schedule: OrderSchedule | None = (
        OrderSchedule.objects.for_tenant(tenant)
        .filter(
            customer_id=order.customer_id,
            template_order=order,
        )
        .filter(Q(is_active=True) | Q(awaiting_confirmation=True))
        .first()
    )
    return schedule


def _return_sentence(schedule: OrderSchedule) -> str:
    """Hele zin per ritme in de taal van het verzoek (61T024); nooit een los ritmelabel."""
    if schedule.frequency == "custom_interval" and schedule.interval_days:
        n = schedule.interval_days
        return ngettext(
            "Deze bestelling komt elke dag terug.",
            "Deze bestelling komt om de %(n)s dagen terug.",
            n,
        ) % {"n": n}
    zinnen = {
        "weekly": _("Deze bestelling komt elke week terug."),
        "biweekly": _("Deze bestelling komt om de week terug."),
        "monthly": _("Deze bestelling komt elke maand terug."),
        "specific_weekdays": _("Deze bestelling komt op de gekozen weekdagen terug."),
    }
    return zinnen.get(
        schedule.frequency, _("Deze bestelling komt volgens het gekozen ritme terug.")
    )


def _apply_schedule_status(context: dict[str, object], schedule: OrderSchedule) -> None:
    context["confirmation_recurring_already_active"] = True
    context["confirmation_recurring_awaiting_confirmation"] = schedule.awaiting_confirmation
    context["confirmation_recurring_active_return_text"] = _return_sentence(schedule)


def _account_owns_order(account: CustomerAccount, tenant: Tenant, order: Order) -> bool:
    return bool(
        account.is_active
        and account.tenant_id == tenant.id
        and account.customer_id == order.customer_id
    )
