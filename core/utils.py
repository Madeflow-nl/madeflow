"""Shared utilities for the core app."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.conf import settings
from django.db.models import QuerySet

if TYPE_CHECKING:
    from core.models import Tenant


def get_non_demo_tenants() -> QuerySet[Tenant]:
    """Alle bakkerijen behalve demo's, voor cron- en beheercommando's.

    Een demo is ``Tenant.is_demo``; de oude domeinlijst ``settings.DEMO_TENANT_DOMAINS``
    telt ook nog mee. Tot 29 nov 2026 telde alleen die lijst, en daardoor kregen klanten
    van een demo als De Zaaikamer echte herinneringsmails over demobestellingen.
    """
    from core.models import Tenant

    qs = Tenant.objects.exclude(is_demo=True)
    demo_domains = getattr(settings, "DEMO_TENANT_DOMAINS", [])
    if not demo_domains:
        return qs
    base_domains = {d.removeprefix("backoffice.") for d in demo_domains}
    return qs.exclude(domain__in=base_domains)
