"""Read-only service voor mail-historie per klant op het klantprofiel.

Bron: `notifications.models.EmailDeliveryLog` (Mailgun webhook events).
Tenant-isolatie expliciet via `.filter(tenant=tenant, recipient_email=...)`
plus `customer.email`-fallback voor klanten zonder e-mailadres (returnt
lege lijst, geen all-records-leak).

Sinds COMMIT_9 als onderdeel van het klantprofiel-traject. Geen
mutatie-paden hier; webhook-handler blijft de write-side.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from notifications.models import EmailDeliveryLog

if TYPE_CHECKING:
    from core.models import Tenant
    from customers.models import Customer


FAILED_EVENT_TYPES = (
    EmailDeliveryLog.EventType.PERMANENT_FAIL,
    EmailDeliveryLog.EventType.TEMPORARY_FAIL,
    EmailDeliveryLog.EventType.COMPLAINED,
)


def get_mail_history_for_customer(
    customer: Customer,
    tenant: Tenant,
    *,
    only_failed: bool = False,
    type_filter: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[EmailDeliveryLog], int]:
    """Returnt (events_page, total_count) voor Mailgun-events van een klant.

    Filter-volgorde: tenant + recipient_email (verplicht) → only_failed → type_filter.
    Klant zonder `customer.email` (lege string): returnt `([], 0)` zonder DB-call.

    `events_page` is gesorteerd op `-created_at` (nieuwste eerst), `limit`
    rows vanaf `offset`. `total_count` is het totaal vóór paginering.
    """
    if not customer.email:
        return [], 0

    qs = EmailDeliveryLog.objects.filter(tenant=tenant, recipient_email=customer.email)
    if only_failed:
        qs = qs.filter(event_type__in=FAILED_EVENT_TYPES)
    if type_filter:
        qs = qs.filter(email_type=type_filter)

    total = qs.count()
    # -id tiebreaker: deterministische volgorde bij gelijke created_at (auto_now_add).
    page = list(qs.order_by("-created_at", "-id")[offset : offset + limit])
    return page, total
