"""Query-helper voor het pakbon-leveringenoverzicht."""

from __future__ import annotations

from typing import Any

from sourcing.models import Levering


def leveringen_voor_overzicht(tenant: Any, *, limit: int = 50) -> list[Levering]:
    """Laatste leveringen voor het overzicht, inclusief regels zonder N+1."""
    return list(
        Levering.objects.for_tenant(tenant)
        .select_related("supplier")
        .prefetch_related("regels__ingredient")
        .order_by("-leveringsdatum", "-created_at")[:limit]
    )
