"""Dashboard visit tracking service."""

from __future__ import annotations

from datetime import datetime

from django.contrib.auth.models import User
from django.utils import timezone

from core.models import Tenant
from orders.models import DashboardVisit


def get_and_update_last_visit(user: User, tenant: Tenant) -> datetime | None:
    """Read previous visit timestamp, then update to now().

    On first-ever visit returns None (caller should show all items).
    Uses ``update_or_create`` for atomicity.

    Args:
        user: The logged-in user.
        tenant: Current tenant.

    Returns:
        Previous ``visited_at`` timestamp, or None if first visit.
    """
    now = timezone.now()

    try:
        # tenant-unscoped: 1:1 op ingelogde user, geen id-input
        visit = DashboardVisit.objects.get(user=user)
        previous = visit.visited_at
        visit.visited_at = now
        visit.save(update_fields=["visited_at", "updated_at"])
        return previous
    except DashboardVisit.DoesNotExist:
        DashboardVisit.objects.create(user=user, tenant=tenant, visited_at=now)
        return None
