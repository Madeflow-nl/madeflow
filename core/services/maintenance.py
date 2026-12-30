"""
Maintenance service functions for managing write locks and maintenance state.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib.auth.models import User
from django.utils import timezone

from core.models import MaintenanceRun, MaintenanceState

if TYPE_CHECKING:
    from core.models import Tenant


def lock_writes(tenant: Tenant, user: User | None = None, reason: str = "") -> MaintenanceState:
    """
    Lock writes (enable maintenance mode) for the given tenant.

    Args:
        tenant: Tenant to lock writes for.
        user: User who is locking writes (optional).
        reason: Reason for locking writes.

    Returns:
        MaintenanceState instance
    """
    state = MaintenanceState.get_state(tenant)
    state.write_locked = True
    state.locked_reason = reason
    state.locked_at = timezone.now()
    state.locked_by = user
    state.save(
        update_fields=["write_locked", "locked_reason", "locked_at", "locked_by", "updated_at"]
    )
    return state


def unlock_writes(tenant: Tenant, user: User | None = None, reason: str = "") -> MaintenanceState:
    """
    Unlock writes (disable maintenance mode) for the given tenant.

    Args:
        tenant: Tenant to unlock writes for.
        user: User who is unlocking writes (optional).
        reason: Reason for unlocking writes.

    Returns:
        MaintenanceState instance
    """
    state = MaintenanceState.get_state(tenant)
    state.write_locked = False
    state.locked_reason = reason or ""
    state.locked_at = None
    state.locked_by = None
    state.save(
        update_fields=["write_locked", "locked_reason", "locked_at", "locked_by", "updated_at"]
    )
    return state


def get_state(tenant: Tenant) -> MaintenanceState:
    """
    Get current maintenance state for the given tenant.

    Returns:
        MaintenanceState instance
    """
    return MaintenanceState.get_state(tenant)


def is_write_locked(tenant: Tenant) -> bool:
    """
    Check if writes are currently locked for the given tenant.

    Returns:
        True if writes are locked, False otherwise
    """
    return get_state(tenant).write_locked


def log_maintenance_run(
    action_type: str,
    user: User | None = None,
    success: bool = False,
    error_message: str = "",
    params: dict[str, Any] | None = None,
    results: dict[str, Any] | None = None,
) -> MaintenanceRun:
    """
    Log a maintenance operation.

    Args:
        action_type: Type of action (PURGE_DRY_RUN, PURGE_EXEC, FULL_SYNC)
        user: User who initiated the action
        success: Whether the action succeeded
        error_message: Error message if failed
        params: Parameters passed to the action
        results: Results of the action

    Returns:
        MaintenanceRun instance
    """
    run = MaintenanceRun.objects.create(
        action_type=action_type,
        user=user,
        success=success,
        error_message=error_message or "",
        params=params or {},
        results=results or {},
        completed_at=timezone.now() if success or error_message else None,
    )
    return run
