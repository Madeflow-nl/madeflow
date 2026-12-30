"""Instellingen van de agent-ingang per tenant, door de eigenaar (ADR-0019).

``anker_ontvanger`` krijgt het nachtelijke controlegetal en de alarmen; ``mail_groet`` sluit een
klantmail van een AI-assistent af. Staat op de rode lijst voor sleutels: alleen de eigenaar in de
backoffice wijzigt dit. Het adres zelf komt niet in het logboek.
"""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.http import HttpRequest

from api.models import AgentInstelling, AgentLogboek
from api.services import agent_logboek
from api.services.agent_token import is_actieve_owner
from core.models import Tenant
from core.services.activity_log import log_activity


def lees(tenant: Tenant) -> AgentInstelling:
    return AgentInstelling.objects.filter(tenant=tenant).first() or AgentInstelling(tenant=tenant)


def zet(
    *,
    tenant: Tenant,
    door: AbstractBaseUser,
    anker_ontvanger: str,
    mail_groet: str,
    request: HttpRequest | None = None,
) -> AgentInstelling:
    """Sla beide velden op (alleen een actieve eigenaar)."""
    if not is_actieve_owner(door, tenant):  # type: ignore[arg-type]
        raise PermissionError("Alleen een eigenaar van deze bakkerij kan dit wijzigen.")
    instelling, _ = AgentInstelling.objects.update_or_create(
        tenant=tenant,
        defaults={"anker_ontvanger": anker_ontvanger.strip(), "mail_groet": mail_groet.strip()},
    )
    agent_logboek.schrijf(
        tenant,
        agent_logboek.Regel(
            tool="instelling",
            domein="beveiliging",
            uitkomst=AgentLogboek.Uitkomst.INFO,
            maker_id=door.pk,
            na={"anker_ontvanger_gezet": bool(instelling.anker_ontvanger)},
        ),
    )
    log_activity(
        tenant=tenant,
        actor=door,
        action="agent_instelling_gewijzigd",
        target_type="tenant",
        target_id=tenant.pk,
        target_label=tenant.name,
        request=request,
    )
    return instelling
