"""Core models package.

Split uit core/models.py voor onderhoudbaarheid:
- maintenance.py: MaintenanceState, MaintenanceRun, MaintenanceTools (admin-stub).
- tenant.py: Tenant + slug-validator (centrale tenant-entiteit).
- tenant_staff.py: TenantStaff (User<->Tenant met rol).
- leads.py: DemoLead, DemoInvite, DemoInviteEvent.
- activity.py: ActivityLog, SupportClick.
- reconciliation.py: ReconciliationAck (aansluit-afwijking als verklaard wegzetten).

Elk model krijgt expliciet `app_label = "core"` zodat Django de db_table-
naam via convention berekent (`core_<modelname>`) — identiek aan de oude
state. Geen migratie nodig. Re-exports houden alle 415 caller-sites en
de 30 cross-app FK's via `"core.Tenant"` ongewijzigd werkend.
"""

from __future__ import annotations

from .activity import ActivityLog, SupportClick
from .audit_log import ActorType, AuditLog
from .google_business import GoogleBusinessConfig
from .leads import DemoInvite, DemoInviteEvent, DemoLead
from .maintenance import MaintenanceRun, MaintenanceState, MaintenanceTools
from .reconciliation import AckScope, ReconciliationAck
from .tenant import RESERVED_TENANT_SLUGS, Tenant, validate_tenant_slug
from .tenant_staff import TenantStaff
from .totp_policy import TenantStaffTotpPolicy

__all__ = [
    "RESERVED_TENANT_SLUGS",
    "AckScope",
    "ActivityLog",
    "ActorType",
    "AuditLog",
    "DemoInvite",
    "DemoInviteEvent",
    "DemoLead",
    "GoogleBusinessConfig",
    "MaintenanceRun",
    "MaintenanceState",
    "MaintenanceTools",
    "ReconciliationAck",
    "SupportClick",
    "Tenant",
    "TenantStaff",
    "TenantStaffTotpPolicy",
    "validate_tenant_slug",
]
