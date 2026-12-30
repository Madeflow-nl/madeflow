"""Signals voor de kassa-app.

Auto-create van `KassaSettings` bij elke nieuwe Tenant zodat het record
gegarandeerd bestaat zonder handmatige stappen. Geregistreerd in
`kassa/apps.py::ready()`. Patroon: `payments/signals.py`.
"""

from __future__ import annotations

from typing import Any

from django.db.models.signals import post_save
from django.dispatch import receiver

from core.models import Tenant
from kassa.models import KassaSettings


@receiver(post_save, sender=Tenant)
def create_kassa_settings(
    sender: type[Tenant], instance: Tenant, created: bool, **kwargs: Any
) -> None:
    """Maak default `KassaSettings` aan bij elke nieuwe Tenant."""
    if created:
        KassaSettings.objects.get_or_create(tenant=instance)
