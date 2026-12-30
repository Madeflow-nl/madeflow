"""Actuele klantbinding voor het lezen van een taalvoorkeur."""

from __future__ import annotations

from django.contrib.auth.models import AnonymousUser, User

from core.models import Tenant
from customers.models import Customer


def get_language_customer(*, tenant: Tenant, user: User | AnonymousUser) -> Customer | None:
    """Geef uitsluitend de eigen actieve klant binnen beide tenantgrenzen."""
    # audit: geen gebruikersactie - uitsluitend een tenantgebonden profiel lezen.
    if not user.is_authenticated or not user.is_active:
        return None
    customer: Customer | None = (
        Customer.objects.for_tenant(tenant)
        .filter(
            customeraccount__tenant=tenant,
            customeraccount__user=user,
            customeraccount__is_active=True,
            customeraccount__user__is_active=True,
        )
        .first()
    )
    return customer
