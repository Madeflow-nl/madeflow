"""De eigenaar bevestigt de administratie die de boekhouder koppelde (PLAN_BOEKHOUDWIZARD V6e).

Tot die bevestiging staat de koppeling op slot (``approval_pending``, V6a): er gaat niets naar het
pakket. De eigenaar ziet de naam van de administratie en wanneer de boekhouder koppelde, vinkt
"Dit is mijn administratie" aan, of ontkoppelt. Opslaan en starten weigert tot het bevestigd is.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from django.db import transaction

from core.models import ActivityLog
from core.services.activity_log import log_activity
from orders.models import AccountingConfig
from orders.services.setup_wizard.contract import GuestConnectPlug
from orders.services.setup_wizard.registry import plug_for

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant

APPROVE_FIRST = (
    "Bevestig eerst dat de administratie die je boekhouder koppelde de jouwe is. "
    "Tot dan gaat er niets naar je boekhouding."
)


class NothingToApprove(Exception):
    """Er staat geen koppeling op slot, of de administratie is nog niet gekozen."""


@dataclass(frozen=True)
class Approval:
    label: str
    connected_on: datetime | None


def _label(config: AccountingConfig) -> str:
    plug = plug_for(config.provider)
    return plug.administration_label(config) if isinstance(plug, GuestConnectPlug) else ""


def pending_approval(tenant: Tenant) -> Approval | None:
    """Wat de eigenaar moet bevestigen, of ``None``. Alleen een gekozen administratie."""
    config = AccountingConfig.objects.for_tenant(tenant).first()
    if config is None or not config.approval_pending or not config.is_active:
        return None
    logged = (
        ActivityLog.objects.filter(tenant=tenant, action="accountant_connected")
        .order_by("-created_at")
        .first()
    )
    return Approval(_label(config), logged.created_at if logged else None)


def accountant_choosing(tenant: Tenant) -> bool:
    """De boekhouder koppelde, maar kiest de administratie nog: geen halve koppeling van de eigenaar."""
    return bool(
        AccountingConfig.objects.for_tenant(tenant)
        .filter(approval_pending=True, is_active=False)
        .exists()
    )


@transaction.atomic
def approve(
    tenant: Tenant,
    *,
    seen: str,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> str:
    """Haal het slot eraf; geeft de administratie terug. Alleen de eigenaar roept dit aan.

    ``seen``: de administratie die op de kaart stond. Koppelde iemand intussen een andere, dan
    geldt het vinkje niet (koude blik 4 dec 2026, 4).
    """
    config = AccountingConfig.objects.select_for_update().for_tenant(tenant).first()
    if config is None or not config.approval_pending or not config.is_active:
        raise NothingToApprove("Er is niets te bevestigen.")
    label = _label(config)
    if label != seen:
        raise NothingToApprove("De administratie is intussen veranderd. Kijk hem opnieuw na.")
    config.approval_pending = False
    config.save(update_fields=["approval_pending", "updated_at"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="accounting_administration_approved",
        target_type="AccountingConfig",
        target_id=config.pk,
        target_label=f"Boekhoudwizard: administratie bevestigd ({label})",
        changes={"administration": label},
        request=request,
    )
    return label
