"""Signals for core app."""

from __future__ import annotations

from django.db.models.signals import post_save
from django.dispatch import receiver

from core.models import Tenant, TenantStaff


@receiver(post_save, sender=Tenant)
def create_owner_for_new_tenant(
    sender: type[Tenant],
    instance: Tenant,
    created: bool,
    **kwargs: object,
) -> None:
    """Maak automatisch een TenantStaff owner record voor nieuwe tenants.

    Werkt alleen als er een '_created_by' attribuut op de tenant is gezet
    door de view/command die de tenant aanmaakt. Dit voorkomt dat het
    signal crasht bij seed_demo_data of migraties waar geen user context is.
    """
    if not created:
        return

    creator = getattr(instance, "_created_by", None)
    if creator is None:
        return

    # Voorkom duplicaten (zou niet moeten voorkomen, maar defensief)
    TenantStaff.objects.get_or_create(
        user=creator,
        tenant=instance,
        defaults={"role": TenantStaff.ROLE_OWNER},
    )
