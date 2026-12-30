"""Reconciliatie: factureerbare orders die buiten de auto-facturatie blijven hangen.

De meta-les van het stille-omzetlek (2026-06-22): een order die wel factureerbaar is
maar nooit door de cron wordt opgepakt, gaf geen alarm. Deze service zet `billable()`
(de single source) af tegen "wat de cron ooit kan oppakken" en levert het verschil:

- **wezen**: de klant heeft geen actief, recurring CustomerAccount -> de cron raakt de
  order nooit aan (``_process_tenant`` filtert op `is_active` + recurring frequentie);
- **te oud**: de order is ouder dan de drempel en nog onverfactureerd, om welke reden
  dan ook (account gepauzeerd, frequentie verkeerd, toekomstige regressie).

Eén signaal, gevoed door `billable()` zodat het nooit uit de selectie loopt.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from django.db.models import Q
from django.utils import timezone

from orders.models import Order

if TYPE_CHECKING:
    from datetime import date

    from django.db.models import QuerySet

    from core.models import Tenant

# Een factureerbare order die zo lang blijft hangen is verdacht: meld 'm.
_STRANDED_AGE_DAYS = 35

# Frequenties waarop de auto-factuur-cron een account oppakt (zie _process_tenant).
_RECURRING_FREQUENCIES = ("weekly", "biweekly", "monthly")


def stranded_billable_orders(tenant: Tenant, *, today: date | None = None) -> QuerySet[Order]:
    """Factureerbare orders die buiten de auto-facturatie blijven hangen (tenant-gescopet).

    Hergebruikt ``Order.objects.billable(tenant)`` als enige bron en filtert daarbinnen
    op de twee strand-redenen (wees OF te oud). Tenant-isolatie erft uit ``billable()``.
    """
    from accounts.models import CustomerAccount

    if today is None:
        today = timezone.localdate()
    threshold = today - timedelta(days=_STRANDED_AGE_DAYS)

    active_customer_ids = CustomerAccount.objects.filter(
        tenant=tenant,
        is_active=True,
        invoice_frequency__in=_RECURRING_FREQUENCIES,
    ).values_list("customer_id", flat=True)

    return Order.objects.billable(tenant).filter(
        Q(effective_date__lt=threshold) | ~Q(customer_id__in=active_customer_ids)
    )


def count_stranded_billable(tenant: Tenant, *, today: date | None = None) -> int:
    """Aantal gestrande factureerbare orders voor een tenant."""
    return stranded_billable_orders(tenant, today=today).count()
