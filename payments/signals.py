"""Signals voor de payments-app.

Auto-create van `TenantPaymentSettings` bij elke nieuwe Tenant zodat
het record gegarandeerd bestaat zonder handmatige stappen. Geregistreerd
in `payments/apps.py::ready()`.
"""

from __future__ import annotations

from typing import Any

from django.db.models.signals import post_save
from django.dispatch import receiver

from core.models import Tenant
from payments.models import TenantPaymentSettings


@receiver(post_save, sender=Tenant)
def create_payment_settings(
    sender: type[Tenant], instance: Tenant, created: bool, **kwargs: Any
) -> None:
    """Maak default `TenantPaymentSettings` aan bij elke nieuwe Tenant."""
    if created:
        TenantPaymentSettings.objects.get_or_create(tenant=instance)
