from __future__ import annotations

from typing import TYPE_CHECKING

from django.http import HttpRequest

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from customers.models import Customer


def account_for_customer(customer: Customer) -> CustomerAccount | None:
    """Geef de CustomerAccount van een Customer terug, of None.

    `CustomerAccount.customer` heeft geen `related_name`, dus de reverse
    OneToOne (`customer.customeraccount`) gooit `DoesNotExist` als er geen
    account is. Customer-paden moeten daarom altijd via deze accessor, nooit
    direct `customer.customeraccount`. Tegenhanger van `get_customer_account`
    voor het request-pad.
    """
    from accounts.models import CustomerAccount

    try:
        return customer.customeraccount
    except CustomerAccount.DoesNotExist:
        return None


def get_customer_account(request: HttpRequest) -> CustomerAccount | None:
    """
    Geeft het CustomerAccount van de ingelogde user bij DEZE bakkerij terug, anders None.
    Nooit direct request.user.customeraccount aanroepen - dat gooit een exception.

    Een sessie is niet aan een host gebonden: een klant van bakkerij A kan zijn cookie op
    de webshop van bakkerij B zetten. Daar is hij een gast. Zonder bakkerij op het verzoek
    of met een account van een andere bakkerij geeft deze functie daarom None (fail-closed),
    zodat prijscategorie, korting en betaalwijzen nooit meereizen.
    """
    if not request.user.is_authenticated:
        return None
    account: CustomerAccount | None = getattr(request.user, "customeraccount", None)
    if account is None:
        return None
    tenant = getattr(request, "tenant", None)
    if tenant is None or account.tenant_id != tenant.pk:
        return None
    return account


def detect_reminder_pattern(account: CustomerAccount) -> int | None:
    """
    Geeft weekdagnummer (0=ma, 6=zo) terug als de klant 2+ orders heeft
    op dezelfde weekdag. Anders None.
    Kijkt uitsluitend naar orders van de gekoppelde Customer.
    """
    from collections import Counter

    from orders.models import Order

    # tenant-unscoped: ids via account.customer (tenant-gebonden)
    orders = Order.objects.filter(customer=account.customer).values_list("created_at", flat=True)
    if len(orders) < 2:
        return None
    day_counts = Counter(dt.weekday() for dt in orders)
    most_common_day, count = day_counts.most_common(1)[0]
    if count >= 2:
        return int(most_common_day)
    return None
