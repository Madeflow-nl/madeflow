"""Service voor het per-bakker conventie-profiel (kennisbank).

Slaat een door de bakker bevestigde noteer-conventie op (in mensentaal) en haalt
'm op om bij her-import als VOORSTEL te tonen - nooit stil toe te passen. Fail-closed:
een lege conventie-zin wordt geweigerd. Tenant-agnostisch op de parameter; de caller
levert de tenant. Eén profiel per bakkerij (OneToOne); een tweede save werkt bij.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
from django.utils import timezone

from core.services.activity_log import log_activity
from recipes.models_convention import BakerRecipeConvention


class ConventionError(Exception):
    """Een conventie-profiel kon niet fail-closed worden opgeslagen (lege zin)."""


def save_convention(
    tenant: Any,
    *,
    summary: str,
    data: dict[str, Any] | None = None,
    actor: AbstractBaseUser | AnonymousUser | None = None,
) -> BakerRecipeConvention:
    """Sla de bevestigde conventie op (upsert per bakkerij) en log de actie.

    De ``summary`` is de leesbare zin die de bakker bevestigde; leeg = fail-closed
    geweigerd (geen verborgen of lege conventie). De gestructureerde ``data`` is een
    hint voor de review, niet de waarheid.
    """
    clean_summary = (summary or "").strip()
    if not clean_summary:
        raise ConventionError("Een conventie-profiel vereist een leesbare zin.")
    convention, _created = BakerRecipeConvention.objects.update_or_create(
        tenant=tenant,
        defaults={
            "summary": clean_summary,
            "data": data or {},
            "confirmed_by": actor if _is_real_user(actor) else None,
            "confirmed_at": timezone.now(),
        },
    )
    log_activity(
        tenant=tenant,
        actor=actor,
        action="recipe_convention_confirmed",
        target_type="recipe_convention",
        target_id=convention.pk,
        target_label=clean_summary[:80],
    )
    return convention


def get_convention(tenant: Any) -> BakerRecipeConvention | None:
    """Haal het conventie-profiel van deze bakkerij op (None als er geen is)."""
    convention: BakerRecipeConvention | None = BakerRecipeConvention.objects.for_tenant(
        tenant
    ).first()
    return convention


def _is_real_user(actor: AbstractBaseUser | AnonymousUser | None) -> bool:
    """Alleen een echt ingelogde user mag als confirmer worden vastgelegd."""
    return actor is not None and bool(getattr(actor, "is_authenticated", False))
