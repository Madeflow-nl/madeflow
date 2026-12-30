"""Voorkeuren-guard + verstuur-wrappers voor de ongevraagde klantmails.

`customer_wants` is de buitendeur-onafhankelijke business-rule (ADR-0002 laag 2):
ook callers die de command-queryset-filter of de serializer overslaan (resend,
Django shell) komen hier langs. De drie wrappers wonen hier zodat het legacy
`notifications/services/__init__.py` netto krimpt; ze blijven `_send_customer_email`
uit het package aanroepen.

Een cadeauorder krijgt geen bakherinnering en geen reviewverzoek
(``gifts.services.mail_policy.order_gets_mail``); die toets gaat vóór de
klantvoorkeur en raakt andere orders van dezelfde klant niet.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db.models import Q

from gifts.services.mail_policy import order_gets_mail
from notifications.context import (
    build_baking_reminder_context,
    build_review_google_context,
    build_review_rating_context,
)
from notifications.services import _send_customer_email

if TYPE_CHECKING:
    from customers.models import Customer
    from orders.models import Order


def customer_wants(email_type: str, customer: Customer) -> bool:
    """Mag deze ongevraagde mail naar deze klant?

    Onbekende types zijn transactionele mails (orderbevestiging e.d.) en gaan
    altijd door. Fail-closed geldt alleen voor de expliciet afmeldbare types.
    """
    if email_type == "baking_reminder":
        return customer.baking_reminder_enabled
    if email_type in ("review_google", "review_rating"):
        return customer.review_request_enabled
    return True


def order_wants_baking_reminder(order: Order) -> bool:
    """Hoort bij deze order een bakherinnering, los van de klantvoorkeur?

    Nee als de bakkerij hem uit heeft staan, of als de order een product met de
    bakherinnering uit bevat (een workshop) en verder niets om te bakken. Een
    vrije regel zonder product telt als iets om te bakken; een order zonder
    zo'n product houdt zijn herinnering.
    """
    if not order.tenant.baking_reminder_enabled:
        return False
    if not order.lines.filter(product__baking_reminder_enabled=False).exists():
        return True
    return order.lines.filter(
        Q(product__isnull=True) | Q(product__baking_reminder_enabled=True)
    ).exists()


def send_baking_reminder(order: Order) -> bool:
    if not order_gets_mail(order, "baking_reminder"):
        return False
    if not order_wants_baking_reminder(order):
        return False
    if order.customer_id and not customer_wants("baking_reminder", order.customer):
        return False
    return _send_customer_email(
        order,
        "baking_reminder",
        "emails/baking_reminder.html",
        build_baking_reminder_context,
    )


def send_review_google(order: Order) -> bool:
    if not order_gets_mail(order, "review_google"):
        return False
    if order.customer_id and not customer_wants("review_google", order.customer):
        return False
    return _send_customer_email(
        order,
        "review_google",
        "emails/review_request_google.html",
        build_review_google_context,
    )


def send_review_rating(order: Order) -> bool:
    if not order_gets_mail(order, "review_rating"):
        return False
    if order.customer_id and not customer_wants("review_rating", order.customer):
        return False
    return _send_customer_email(
        order,
        "review_rating",
        "emails/review_request_rating.html",
        build_review_rating_context,
    )
