"""Credentiallevenscyclus voor de pakbon-print-agent.

De module is de enige plek die ruwe print-agent-credentials genereert of hasht.
Een credential wordt eenmaal teruggegeven bij uitgifte; database en auditlog
bevatten uitsluitend veilige metadata. Spiegel van
``production.services.oven_screen_device`` met eigen prefix ``pba_``.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, TypeGuard

from django.db import transaction
from django.utils import timezone

from core.services.activity_log import log_activity
from orders.models import PakbonPrintAgent

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.http import HttpRequest

    from core.models import Tenant

_SECRET_BYTES = 32
_SECRET_PREFIX = "pba_"
_SECRET_PATTERN = re.compile(r"^pba_[A-Za-z0-9_-]{43}$")


@dataclass(frozen=True, slots=True)
class IssuedPakbonPrintCredential:
    """Eenmalig resultaat van credentialuitgifte.

    ``raw_secret`` is nodig voor de directe overdracht aan de print-computer,
    maar wordt bewust niet opgenomen in ``repr`` of ``str``.
    """

    agent: PakbonPrintAgent
    raw_secret: str = field(repr=False)


def hash_pakbon_print_secret(raw_secret: str) -> str:
    """Maak de vaste SHA-256-databasewaarde voor een ruw agent-credential."""
    return hashlib.sha256(raw_secret.encode("utf-8")).hexdigest()


def is_well_formed_pakbon_print_secret(raw_secret: object) -> TypeGuard[str]:
    """Accepteer uitsluitend het exacte schema dat de issuer genereert."""
    return isinstance(raw_secret, str) and _SECRET_PATTERN.fullmatch(raw_secret) is not None


@transaction.atomic
def issue_pakbon_print_credential(
    *,
    tenant: Tenant,
    label: str,
    actor: AbstractBaseUser | None = None,
    request: HttpRequest | None = None,
) -> IssuedPakbonPrintCredential:
    """Maak een agent en geef het ruwe secret precies in dit resultaat terug.

    Contract: ``label`` wordt getrimd en mag niet leeg zijn; binnen ``tenant`` mag
    er geen actieve agent met hetzelfde label bestaan (``ValueError``, de
    UniqueConstraint op het model is het vangnet bij een race). Schrijft exact
    een ``ActivityLog``-rij zonder secret of hash; faalt de log, dan rolt de
    aanmaak terug.
    """
    normalized_label = label.strip()
    if not normalized_label:
        raise ValueError("Een label voor de print-agent is verplicht.")
    if not tenant.pakbon_print_enabled:
        raise ValueError(
            "De print-agent-koppeling staat uit voor deze bakkerij; zet "
            "'pakbon_print_enabled' aan (beheer, Lokale apparaten) en probeer opnieuw."
        )
    label_in_use = (
        PakbonPrintAgent.objects.for_tenant(tenant)
        .filter(label=normalized_label, revoked_at__isnull=True)
        .exists()
    )
    if label_in_use:
        raise ValueError(
            f"Er is al een actieve print-agent met label '{normalized_label}'; "
            "trek die eerst in of kies een ander label."
        )

    raw_secret = f"{_SECRET_PREFIX}{secrets.token_urlsafe(_SECRET_BYTES)}"
    agent = PakbonPrintAgent.objects.create(
        tenant=tenant,
        label=normalized_label,
        token_hash=hash_pakbon_print_secret(raw_secret),
    )
    log_activity(
        tenant=tenant,
        actor=actor,
        action="pakbon_print_agent_created",
        target_type="pakbon_print_agent",
        target_id=agent.pk,
        target_label=agent.label,
        request=request,
    )
    return IssuedPakbonPrintCredential(agent=agent, raw_secret=raw_secret)


def get_active_pakbon_print_agent(
    *,
    tenant: Tenant | None,
    raw_secret: object,
) -> PakbonPrintAgent | None:
    """Vind een actieve agent binnen de vooraf bepaalde tenant, anders ``None``.

    Contract: fail-closed. Ontbrekende tenant of een misvormd secret geeft
    ``None`` zonder databasequery; een onbekend, ingetrokken of cross-tenant
    secret geeft ``None`` met precies een query. Staat ``pakbon_print_enabled`` uit,
    dan bestaat de koppeling niet: ook een geldig credential geeft ``None`` zonder
    query. Schrijft niets.
    """
    if tenant is None or not tenant.pakbon_print_enabled:
        return None
    if not is_well_formed_pakbon_print_secret(raw_secret):
        return None

    agent: PakbonPrintAgent | None = (
        PakbonPrintAgent.objects.for_tenant(tenant)
        .filter(
            token_hash=hash_pakbon_print_secret(raw_secret),
            revoked_at__isnull=True,
        )
        .first()
    )
    return agent


def revoke_pakbon_print_credential(
    *,
    tenant: Tenant | None,
    agent_id: int,
    actor: AbstractBaseUser | None = None,
    request: HttpRequest | None = None,
) -> bool:
    """Trek exact een actieve agent binnen ``tenant`` in; faal anders gesloten.

    Contract: ``True`` alleen als een actieve agent van deze tenant is
    ingetrokken (``revoked_at`` gezet, een ``ActivityLog``-rij). Onbekend, al
    ingetrokken, cross-tenant of ``tenant=None`` geeft ``False`` zonder write.
    """
    if tenant is None:
        return False
    return _revoke_pakbon_print_credential(
        tenant=tenant,
        agent_id=agent_id,
        actor=actor,
        request=request,
    )


@transaction.atomic
def _revoke_pakbon_print_credential(
    *,
    tenant: Tenant,
    agent_id: int,
    actor: AbstractBaseUser | None,
    request: HttpRequest | None,
) -> bool:
    """Voer lookup, intrekking en audit atomisch uit na tenantvalidatie."""
    agent = (
        PakbonPrintAgent.objects.for_tenant(tenant)
        .filter(pk=agent_id, revoked_at__isnull=True)
        .first()
    )
    if agent is None:
        return False

    agent.revoked_at = timezone.now()
    agent.save(update_fields=["revoked_at"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="pakbon_print_agent_revoked",
        target_type="pakbon_print_agent",
        target_id=agent.pk,
        target_label=agent.label,
        request=request,
    )
    return True
