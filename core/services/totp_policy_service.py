"""Service-laag om de 2FA-hoofdschakelaar en per-rol-policy te muteren.

Twee lagen (ADR-0002): de ``BeveiligingForm`` is de buitendeur (nette 400), deze
service is het fail-closed vangnet voor callers die de Form omzeilen. Elke mutatie
wordt geaudit; het UITzetten van de hoofdschakelaar is een bewuste risk-acceptance
die een expliciete ``confirm=True`` eist en een eigen audit-regel krijgt.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from core.models import TenantStaff, TenantStaffTotpPolicy
from core.services.activity_log import log_activity

if TYPE_CHECKING:
    from django.contrib.auth.models import User
    from django.http import HttpRequest

    from core.models import Tenant

# Alleen baker/employee zijn instelbaar: owner wordt in code afgedwongen zolang de
# master aan staat, cashier is n.v.t. (PIN op gedeelde kassa-host).
CONFIGURABLE_ROLES: tuple[str, ...] = (TenantStaff.ROLE_BAKER, TenantStaff.ROLE_EMPLOYEE)


def set_totp_master(
    *,
    tenant: Tenant,
    active: bool,
    actor: User,
    confirm: bool = False,
    request: HttpRequest | None = None,
) -> None:
    """Zet de tenant-brede 2FA-hoofdschakelaar (``Tenant.totp_active``).

    Het uitzetten haalt de bescherming voor de hele tenant weg (ook voor de
    eigenaar) en eist daarom ``confirm=True``: een caller die de buitendeur
    omzeilt kan 2FA niet stil uitzetten. Demo-tenants worden sowieso nooit
    afgedwongen (``requires_totp`` sluit ze uit), dus de master is daar cosmetisch.

    Raises:
        ValidationError: bij een aan->uit-overgang zonder ``confirm=True``.
    """
    old = bool(tenant.totp_active)
    turning_off = old and not active
    if turning_off and not confirm:
        raise ValidationError(
            gettext(
                "Bevestig dat je tweestapsverificatie voor het hele team uitzet. "
                "Daarna is niemand in de bakkerij beschermd, ook jij niet."
            )
        )
    if old == active:
        return  # geen wijziging, geen audit-ruis

    tenant.totp_active = active
    tenant.save(update_fields=["totp_active"])

    # Uitzetten = expliciete risk-acceptance (wie = actor, wanneer = created_at).
    action = "totp_master_enabled" if active else "totp_master_disabled"
    log_activity(
        tenant=tenant,
        actor=actor,
        action=action,
        target_type="tenant",
        target_id=tenant.pk,
        target_label=tenant.name,
        changes={"totp_active": {"old": old, "new": active}},
        request=request,
    )


def set_role_policy(
    *,
    tenant: Tenant,
    role: str,
    required: bool,
    actor: User,
    request: HttpRequest | None = None,
) -> TenantStaffTotpPolicy:
    """Zet de 2FA-plicht voor één instelbare rol (baker/employee) binnen een tenant.

    Tenant-gescoopt via ``update_or_create``; een rij van een andere tenant blijft
    onzichtbaar. Owner/cashier (en onbekende rollen) worden geweigerd: het vangnet
    achter de buitendeur, die deze rollen niet eens als veld aanbiedt.

    Raises:
        ValidationError: als ``role`` niet baker of employee is.
    """
    if role not in CONFIGURABLE_ROLES:
        raise ValidationError(
            gettext(
                "Rol '%(rol)s' kan niet als 2FA-instelling worden gezet "
                "(alleen Bakker en Medewerker)."
            )
            % {"rol": role}
        )

    policy, created = TenantStaffTotpPolicy.objects.update_or_create(
        tenant=tenant,
        role=role,
        defaults={"required": required},
    )

    log_activity(
        tenant=tenant,
        actor=actor,
        action="totp_policy_set",
        target_type="tenant_staff_totp_policy",
        target_id=policy.pk,
        target_label=policy.get_role_display(),
        changes={"required": {"new": required}},
        request=request,
    )
    return policy
