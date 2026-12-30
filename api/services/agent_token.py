"""Levenscyclus van agent-sleutels (ADR-0018, docs/features/agent-ingang.md).

De enige plek die ruwe agent-geheimen maakt of hasht. Een geheim komt precies één keer
terug bij uitgifte; database, activiteitenlog en mail bevatten alleen veilige metadata.
Patroon van ``orders.services.pakbon_print_agent``, met scopes, verloop en een makercontrole.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, TypeGuard

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from api.models import AgentScope, AgentToken
from core.models import TenantStaff
from core.services.activity_log import log_activity
from products.models import Product

if TYPE_CHECKING:
    from django.contrib.auth.models import User
    from django.http import HttpRequest

    from core.models import Tenant

_SECRET_BYTES = 32
_SECRET_PREFIX = "mfa_"
_SECRET_PATTERN = re.compile(r"^mfa_[A-Za-z0-9_-]{43}$")
TOEGESTANE_LOOPTIJDEN = (30, 60, 90)


@dataclass(frozen=True, slots=True)
class UitgegevenSleutel:
    """Eenmalig resultaat van uitgifte; ``geheim`` staat bewust niet in ``repr``."""

    token: AgentToken
    geheim: str = field(repr=False)


def hash_geheim(geheim: str) -> str:
    """De vaste SHA-256-waarde die in de database staat."""
    return hashlib.sha256(geheim.encode("utf-8")).hexdigest()


def is_goed_gevormd(geheim: object) -> TypeGuard[str]:
    """Alleen het exacte schema dat ``geef_uit`` maakt."""
    return isinstance(geheim, str) and _SECRET_PATTERN.fullmatch(geheim) is not None


def is_actieve_owner(user: User | None, tenant: Tenant) -> bool:
    """De maker moet een actieve owner van deze tenant zijn (ADR-0018 Regel 2, D11)."""
    if user is None or not user.is_active:
        return False
    return bool(
        TenantStaff.objects.for_tenant(tenant)
        .filter(user=user, is_active=True, role=TenantStaff.ROLE_OWNER)
        .exists()
    )


def _boekingsproduct(tenant: Tenant, product_id: int | None) -> Product | None:
    """Het product van een websitesleutel, alleen binnen de eigen tenant; de controle doet ``clean``."""
    if product_id is None:
        return None
    product: Product | None = (
        Product.objects.for_tenant(tenant).select_related("parent").filter(pk=product_id).first()
    )
    if product is None:
        raise ValueError("Dit is geen boekingsproduct van deze bakkerij.")
    return product


@transaction.atomic
def geef_uit(
    *,
    tenant: Tenant,
    door: User,
    label: str,
    scopes: list[str],
    dagen: int,
    request: HttpRequest | None = None,
    boekingsproduct_id: int | None = None,
) -> UitgegevenSleutel:
    """Maak een sleutel en geef het geheim precies in dit resultaat terug.

    Contract: alleen een actieve owner van ``tenant`` geeft uit (``PermissionError``);
    ``dagen`` is 30, 60 of 90; label en rechten worden gevalideerd door ``full_clean``
    (``ValueError`` met de melding). Schrijft één activiteitenregel en mailt alle owners,
    nooit met het geheim.
    """
    if not is_actieve_owner(door, tenant):
        raise PermissionError(_("Alleen een eigenaar van deze bakkerij kan een sleutel maken."))
    if dagen not in TOEGESTANE_LOOPTIJDEN:
        raise ValueError(_("Kies een looptijd van 30, 60 of 90 dagen."))
    geheim = f"{_SECRET_PREFIX}{secrets.token_urlsafe(_SECRET_BYTES)}"
    nu = timezone.now()
    token = AgentToken(
        tenant=tenant,
        uitgegeven_door=door,
        label=label.strip(),
        token_hash=hash_geheim(geheim),
        prefix=geheim[:8],
        scopes=list(scopes),
        boekingsproduct=_boekingsproduct(tenant, boekingsproduct_id),
        verloopt_op=nu + timedelta(days=dagen),
        created_at=nu,
    )
    try:
        token.full_clean(exclude=["created_at"])
    except ValidationError as exc:
        raise ValueError(" ".join(exc.messages)) from exc
    if (
        AgentToken.objects.for_tenant(tenant)
        .filter(label=token.label, revoked_at__isnull=True)
        .exists()
    ):
        raise ValueError(_("Er is al een actieve sleutel met deze naam."))
    token.save()
    log_activity(
        tenant=tenant,
        actor=door,
        action="agent_token_created",
        target_type="agent_token",
        target_id=token.pk,
        target_label=token.label,
        changes={
            "scopes": token.scopes,
            "dagen": dagen,
            "boekingsproduct": token.boekingsproduct_id,
        },
        request=request,
    )
    transaction.on_commit(lambda: _meld_eigenaren(token, door, aangemaakt=True))
    return UitgegevenSleutel(token=token, geheim=geheim)


def vind(*, tenant: Tenant | None, geheim: object, nu: datetime | None = None) -> AgentToken | None:
    """De bruikbare sleutel bij dit geheim binnen de host-tenant, anders ``None``.

    Fail-closed: geen tenant, misvormd geheim, onbekend, ingetrokken, verlopen of een
    maker die geen actieve owner meer is geeft ``None``. Schrijft niets.
    """
    if tenant is None or not is_goed_gevormd(geheim):
        return None
    token: AgentToken | None = (
        AgentToken.objects.for_tenant(tenant)
        .select_related("uitgegeven_door")
        .filter(token_hash=hash_geheim(geheim), revoked_at__isnull=True)
        .first()
    )
    if token is None or not token.is_bruikbaar(nu or timezone.now()):
        return None
    if not is_actieve_owner(token.uitgegeven_door, tenant):
        return None
    return token


@transaction.atomic
def trek_in(
    *,
    tenant: Tenant,
    token_id: int,
    door: User | None,
    request: HttpRequest | None = None,
) -> bool:
    """Trek één actieve sleutel van ``tenant`` in; ``False`` zonder write als dat niet kan.

    ``door=None`` is de platform-noodroute (management-command). Via de backoffice moet
    ``door`` een actieve owner zijn (``PermissionError``).
    """
    if door is not None and not is_actieve_owner(door, tenant):
        raise PermissionError(_("Alleen een eigenaar van deze bakkerij kan een sleutel intrekken."))
    token = (
        AgentToken.objects.for_tenant(tenant)
        .select_for_update()
        .filter(pk=token_id, revoked_at__isnull=True)
        .first()
    )
    if token is None:
        return False
    token.revoked_at = timezone.now()
    token.save(update_fields=["revoked_at"])
    log_activity(
        tenant=tenant,
        actor=door,
        action="agent_token_revoked",
        target_type="agent_token",
        target_id=token.pk,
        target_label=token.label,
        request=request,
    )
    transaction.on_commit(lambda: _meld_eigenaren(token, door, aangemaakt=False))
    return True


def _meld_eigenaren(token: AgentToken, door: User | None, *, aangemaakt: bool) -> None:
    """Mail alle actieve owners van de tenant over een nieuwe of ingetrokken sleutel (5a).

    Bevat label, rechten, wie, wanneer en verloop; nooit het geheim of de hash.
    """
    from branding.models import BrandKit
    from notifications.context import _build_brand_context
    from notifications.services import send_email

    tenant = token.tenant
    wie = (door.get_full_name() or door.email) if door is not None else "MadeFlow (beheer)"
    onderwerp = (
        f"Nieuwe sleutel voor een AI-assistent bij {tenant.name}"
        if aangemaakt
        else f"Sleutel voor een AI-assistent ingetrokken bij {tenant.name}"
    )
    labels = dict(AgentScope.choices)
    context = _build_brand_context(tenant, BrandKit.load(tenant))
    context.update(
        {
            "subject": onderwerp,
            "preheader": onderwerp,
            "aangemaakt": aangemaakt,
            "label": token.label,
            "prefix": token.prefix,
            "rechten": [labels.get(s, s) for s in token.scopes],
            "wie": wie,
            "wanneer": timezone.localtime(token.revoked_at or token.created_at),
            "verloopt_op": timezone.localtime(token.verloopt_op),
        }
    )
    owners = (
        TenantStaff.objects.for_tenant(tenant)
        .filter(is_active=True, role=TenantStaff.ROLE_OWNER, user__is_active=True)
        .select_related("user")
    )
    for staff in owners:
        if staff.user.email:
            send_email(
                template_name="emails/agent_token_melding.html",
                context=context,
                recipient_email=staff.user.email,
                subject=onderwerp,
                tenant=tenant,
                email_type="agent_token_melding",
            )


def zet_ingang(
    *, tenant: Tenant, aan: bool, door: User, request: HttpRequest | None = None
) -> bool:
    """Zet de tenantvlag ``agent_api_actief`` (alleen een actieve owner); ``True`` bij een wijziging.

    Uitzetten trekt geen sleutels in; ze werken weer zodra de vlag weer aan staat.
    """
    if not is_actieve_owner(door, tenant):
        raise PermissionError(_("Alleen een eigenaar van deze bakkerij kan dit wijzigen."))
    if tenant.agent_api_actief == aan:
        return False
    tenant.agent_api_actief = aan
    tenant.save(update_fields=["agent_api_actief"])
    log_activity(
        tenant=tenant,
        actor=door,
        action="agent_ingang_aan" if aan else "agent_ingang_uit",
        target_type="tenant",
        target_id=tenant.pk,
        target_label=tenant.name,
        request=request,
    )
    return True
