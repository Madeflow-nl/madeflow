"""Klant vinden-of-maken op e-mailadres, gedeeld door checkout en account-aanmaak."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import IntegrityError

from customers.models import Customer

if TYPE_CHECKING:
    from core.models import Tenant


def get_or_create_customer_by_email(
    *, tenant: Tenant, name: str, email: str, phone: str
) -> Customer:
    """Als :func:`find_or_create_customer_by_email`, zonder de aangemaakt-vlag."""
    return find_or_create_customer_by_email(tenant=tenant, name=name, email=email, phone=phone)[0]


def find_or_create_customer_by_email(
    *, tenant: Tenant, name: str, email: str, phone: str
) -> tuple[Customer, bool]:
    """Vind of maak de klant op e-mailadres (case-insensitive).

    Waarheids-contract: geeft altijd een klant van deze tenant terug en muteert
    een bestaand record nooit - naam en telefoon uit het verzoek gelden alleen
    bij een nieuw record. Gedeeld door de webshop-checkout en het aanmaken van
    een account zonder bestelling.

    iexact + IntegrityError-vangnet: de unique constraint is Lower(email), dus een
    exact-match-lookup mist een bestaand record bij casing-verschil en de create
    faalt dan op de DB-constraint. Bij een gelijktijdige create (race) levert het
    vangnet de bestaande klant i.p.v. een 500. Tenant-gescopet zodat een klant van
    een andere tenant nooit op e-mailadres wordt hergebruikt.

    De tweede waarde is True alleen als dit verzoek het record heeft aangemaakt
    (niet bij het race-vangnet): zo weet de checkout of een gast op een al
    bestaand klantrecord bestelt.
    """
    # audit: geen gebruikersactie - klant-actie webshop-checkout
    customer: Customer | None = (
        Customer.objects.for_tenant(tenant).filter(email__iexact=email).first()
    )
    if customer is not None:
        return customer, False
    try:
        created: Customer = Customer.objects.create(
            tenant=tenant, name=name, email=email, phone=phone
        )
        return created, True
    except IntegrityError:
        customer = Customer.objects.for_tenant(tenant).filter(email__iexact=email).first()
        if customer is None:
            raise
        return customer, False
