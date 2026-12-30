"""Beheer van de redenen voor "Geen omzet" (docs/features/afrekenkeuze-bij-afronden.md).

Elke bakkerij houdt haar eigen lijst bij. Een reden wordt nooit verwijderd, alleen
uitgezet: bestellingen die hem eerder kregen, houden hun eigen kopie van de naam.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db.models import Max

from core.exceptions import ServiceError
from core.services.activity_log import log_activity

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import NoRevenueReason


ACTION = "no_revenue_reason_changed"


class ReasonError(ServiceError):
    """De reden kan niet worden opgeslagen."""


def all_reasons(tenant: Tenant) -> Any:
    """Alle redenen van deze bakkerij, ook de uitgezette; maakt zo nodig de standaardlijst."""
    from orders.models import NoRevenueReason
    from orders.services.order_settlement import reasons_for

    reasons_for(tenant)
    return NoRevenueReason.objects.filter(tenant=tenant)


def _name_taken(tenant: Tenant, name: str, skip_pk: int | None) -> bool:
    from orders.models import NoRevenueReason

    qs = NoRevenueReason.objects.filter(tenant=tenant, name__iexact=name)
    if skip_pk is not None:
        qs = qs.exclude(pk=skip_pk)
    return qs.exists()


def save_reason(
    tenant: Tenant, name: str, *, actor: Any, reason: NoRevenueReason | None = None
) -> NoRevenueReason:
    """Voeg een reden toe of geef een bestaande een andere naam.

    Raises:
        ReasonError: lege naam, of een naam die deze bakkerij al gebruikt.
    """
    from orders.models import NoRevenueReason

    name = name.strip()
    if not name:
        raise ReasonError("Vul een naam in.")
    if _name_taken(tenant, name, reason.pk if reason else None):
        raise ReasonError("Deze reden bestaat al.")
    if reason is None:
        last = NoRevenueReason.objects.filter(tenant=tenant).aggregate(m=Max("sort_order"))["m"]
        reason = NoRevenueReason.objects.create(
            tenant=tenant, name=name, sort_order=(last if last is not None else -1) + 1
        )
        changes: dict[str, Any] = {"naam": name}
    else:
        changes = {"naam": [reason.name, name]}
        reason.name = name
        reason.save(update_fields=["name"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action=ACTION,
        target_type="no_revenue_reason",
        target_id=reason.pk,
        target_label=reason.name,
        changes=changes,
    )
    return reason


def set_active(reason: NoRevenueReason, active: bool, *, actor: Any) -> None:
    """Zet een reden aan of uit; uitgezet is hij niet meer te kiezen bij afronden."""
    if reason.is_active == active:
        return
    reason.is_active = active
    reason.save(update_fields=["is_active"])
    log_activity(
        tenant=reason.tenant,
        actor=actor,
        action=ACTION,
        target_type="no_revenue_reason",
        target_id=reason.pk,
        target_label=reason.name,
        changes={"actief": active},
    )
