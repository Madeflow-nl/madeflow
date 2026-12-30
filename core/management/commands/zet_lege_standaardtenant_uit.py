"""Zet de lege tenant ``default`` uit in een eigen installatie.

Migratie ``core/0002_create_default_tenant`` maakt een tenant ``default``; migraties blijven
zoals ze zijn. Na ``make bakkerij`` is die tenant overbodig en verschijnt hij als lege webshop
op ``default.<domein>`` en in de bakkerijlijst. Dit commando zet hem alleen uit
(``is_active=False``) als er een andere actieve bakkerij is en hij leeg is: geen medewerkers,
geen bestellingen, geen klanten en geen producten. Anders verandert er niets.
Zie docs/features/zelf-installeren.md.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand

if TYPE_CHECKING:
    from core.models import Tenant

STANDAARD_SLUG = "default"


def tenant_in_gebruik(tenant: Tenant) -> bool:
    """Heeft deze bakkerij medewerkers, bestellingen, klanten of producten?"""
    from core.models import TenantStaff
    from customers.models import Customer
    from orders.models import Order
    from products.models import Product

    return (
        TenantStaff.objects.filter(tenant=tenant).exists()
        or Order.objects.filter(tenant=tenant).exists()
        or Customer.objects.filter(tenant=tenant).exists()
        or Product.objects.filter(tenant=tenant).exists()
    )


def standaardtenant_uitzetten() -> str:
    """Zet de lege standaardtenant uit; geeft terug wat er gebeurde (voor de uitvoer)."""
    # audit: geen gebruikersactie - installatiestap vanaf de commandoregel
    from core.models import Tenant

    tenant = Tenant.objects.filter(slug=STANDAARD_SLUG, is_active=True).first()
    if tenant is None:
        return "Geen actieve standaardtenant; niets gewijzigd."
    if not Tenant.objects.filter(is_active=True).exclude(pk=tenant.pk).exists():
        return "Geen andere actieve bakkerij; standaardtenant blijft aan."
    if tenant_in_gebruik(tenant):
        return "Standaardtenant is in gebruik; blijft aan."
    tenant.is_active = False
    tenant.save(update_fields=["is_active"])
    return "Lege standaardtenant uitgezet."


class Command(BaseCommand):
    help = "Zet de lege tenant 'default' uit zodra er een eigen bakkerij is (eigen installatie)."

    def handle(self, *args: Any, **options: Any) -> None:
        self.stdout.write(standaardtenant_uitzetten())
