"""De boekhouder koppelt het pakket met zijn code (PLAN_BOEKHOUDWIZARD V6c, 3 dec 2026).

Alleen bij een pakket dat ``GuestConnectPlug`` levert. Koppelen hoort bij de uitnodiging én bij de
browser waarin de boekhouder begon (cookie met een willekeurige waarde, zie
``core/services/oauth_guest.py``). Wat de boekhouder koppelt staat op slot (``approval_pending``):
er gaat niets naar het pakket tot de eigenaar de administratie bevestigt. Een bestaande koppeling
vervangt hij nooit, en is er ooit iets verstuurd, dan koppelt de eigenaar. Bij afronden wordt de
uitnodiging opnieuw gezocht onder een rij-slot: ingetrokken of verlopen tijdens het koppelen is
geen koppeling.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from core.exceptions import AccountingSyncError
from core.services.activity_log import log_activity
from core.services.oauth_guest import (
    claim_guest_callback,
    hash_browser_secret,
    new_browser_secret,
)
from orders.models import AccountantInvite, AccountingConfig
from orders.services.accounting_delivery_state import last_place
from orders.services.accounting_disconnect import has_live_keys
from orders.services.setup_wizard.contract import GuestConnectPlug
from orders.services.setup_wizard.draft import get_draft
from orders.services.setup_wizard.invite import find_invite, hash_token
from orders.services.setup_wizard.registry import plug_for

if TYPE_CHECKING:
    from django.http import HttpRequest

    from core.models import Tenant

# Het pad van de boekhouderpagina's: de cookie gaat alleen daarheen.
COOKIE_NAME = "mf_boekhouder_koppelen"
COOKIE_PATH = "/orders/boekhouder/"
COOKIE_SECONDS = 600
# Hoe lang de boekhouder zijn administratie kan kiezen; de lijst staat alleen in de cache (V6d).
CHOICE_SECONDS = 1800
_CHOICES_PREFIX = "boekhouder_keuze:"
RETURN_TO_ACCOUNTANT = "boekhouder"

DEAD = "Deze code werkt niet meer. Vraag je klant om een nieuwe."
FAILED = "Koppelen lukte niet. Probeer het opnieuw, of vraag je klant om zelf te koppelen."
TAKEN = "Er is al een koppeling. Je klant past die zelf aan."
# Er ging al eens iets naar het pakket: dan koppelt de klant zelf (zie ``guest_may_connect``).
OWNER_CONNECTS = "Je klant koppelt het pakket zelf. Vraag daarna om een nieuwe code."
EXPIRED = "Je keuze is verlopen. Koppel opnieuw met je eigen login."


class ConnectRefused(Exception):
    """Koppelen kan of mag niet; de tekst is voor de boekhouder. Er is niets bewaard."""


def _guest_plug(tenant: Tenant) -> tuple[str, GuestConnectPlug] | None:
    draft = get_draft(tenant)
    if draft is None or not draft.package:
        return None
    plug = plug_for(draft.package)
    return (draft.package, plug) if isinstance(plug, GuestConnectPlug) else None


def refusal(tenant: Tenant, invite: AccountantInvite) -> str:
    """Leeg als de boekhouder mag koppelen, anders de reden."""
    if not invite.may_connect:
        return "Je klant koppelt het pakket zelf."
    if _guest_plug(tenant) is None:
        return "Bij dit pakket koppelt je klant zelf."
    package = found[0] if (found := _guest_plug(tenant)) else ""
    config = AccountingConfig.objects.for_tenant(tenant).first()
    if config is None:
        return ""
    if last_place(config.tenant_id, package) or last_place(config.tenant_id, config.provider):
        return OWNER_CONNECTS
    return "" if _replaceable(config, package) else TAKEN


def _replaceable(config: AccountingConfig, package: str) -> bool:
    """Alleen wat de boekhouder zelf koppelde en nog niet bevestigd is, of wat helemaal los is.

    Ooit verstuurd met het pakket dat nu gekoppeld wordt, of met het pakket van de oude koppeling:
    dan koppelt de eigenaar (koude blik 4 dec 2026, 5).
    """
    if last_place(config.tenant_id, package) or last_place(config.tenant_id, config.provider):
        return False
    if config.approval_pending:
        return True
    return not config.is_active and not has_live_keys(config)


def start(tenant: Tenant, invite: AccountantInvite, raw_token: str) -> tuple[str, str]:
    """Het adres bij het pakket en de waarde voor de cookie (``code:browserwaarde``)."""
    reason = refusal(tenant, invite)
    found = _guest_plug(tenant)
    if reason or found is None:
        raise ConnectRefused(reason)
    secret = new_browser_secret()
    url = found[1].authorize_url(tenant, RETURN_TO_ACCOUNTANT, invite.pk, secret)
    return url, f"{raw_token}:{secret}"


@dataclass(frozen=True)
class Finished:
    raw_token: str
    # De administratie moet nog gekozen worden; de lijst staat in de cache onder deze browser.
    must_choose: bool


def _choices_key(invite_id: int, secret: str) -> str:
    return f"{_CHOICES_PREFIX}{invite_id}:{hash_browser_secret(secret)}"


def _own_cookie(invite: AccountantInvite, cookie: str) -> str:
    """De browserwaarde als de cookie bij deze uitnodiging hoort, anders leeg."""
    raw_token, _sep, secret = cookie.partition(":")
    return secret if raw_token and hash_token(raw_token) == invite.token_hash else ""


def pending_choices(invite: AccountantInvite, cookie: str) -> list[dict[str, str]]:
    """De administraties die alleen deze browser mag zien; leeg als er niets te kiezen is."""
    secret = _own_cookie(invite, cookie)
    found = cache.get(_choices_key(invite.pk, secret)) if secret else None
    return list(found) if isinstance(found, list) else []


def finish(tenant: Tenant, cookie: str, key: str, request: HttpRequest) -> Finished:
    """Rond af in de browser die begon; daarna naar de pagina, of eerst de administratie kiezen."""
    raw_token, _sep, secret = cookie.partition(":")
    invite = find_invite(tenant=tenant, raw_token=raw_token)
    found = _guest_plug(tenant)
    if invite is None or found is None:
        raise ConnectRefused(DEAD)
    package, plug = found
    parked = claim_guest_callback(
        key, tenant_id=tenant.pk, provider=package, invite_id=invite.pk, browser_secret=secret
    )
    if parked is None:
        raise ConnectRefused(FAILED)
    choices = _store(tenant, invite.pk, package, plug, parked.code, request)
    if choices:
        cache.set(_choices_key(invite.pk, secret), choices, timeout=CHOICE_SECONDS)
    return Finished(raw_token, bool(choices))


def choose(
    tenant: Tenant, invite: AccountantInvite, cookie: str, code: str, request: HttpRequest
) -> None:
    """De boekhouder kiest de administratie; alleen de keuze komt in de koppeling."""
    choices = pending_choices(invite, cookie)
    found = _guest_plug(tenant)
    if not choices or found is None:
        raise ConnectRefused(EXPIRED)
    with transaction.atomic():
        _alive(tenant, invite.pk)
        config = AccountingConfig.objects.select_for_update().for_tenant(tenant).first()
        if config is None or not config.approval_pending:
            raise ConnectRefused(TAKEN)
    # Buiten de transactie: rekeningen ophalen gaat via de tokenketen op een eigen verbinding.
    try:
        found[1].choose(config, code, choices, request)
    except Exception as exc:
        # Geen halve koppeling: uit tot het opnieuw lukt; de lijst blijft om opnieuw te kiezen.
        AccountingConfig.objects.for_tenant(tenant).filter(pk=config.pk).update(is_active=False)
        reason = str(exc) if isinstance(exc, AccountingSyncError) else FAILED
        raise ConnectRefused(reason) from exc
    cache.delete(_choices_key(invite.pk, _own_cookie(invite, cookie)))


def _alive(tenant: Tenant, invite_id: int) -> AccountantInvite:
    invite: AccountantInvite | None = (
        AccountantInvite.objects.for_tenant(tenant)
        .select_for_update()
        .filter(
            pk=invite_id,
            used_at__isnull=True,
            revoked_at__isnull=True,
            expires_at__gt=timezone.now(),
        )
        .first()
    )
    if invite is None:
        raise ConnectRefused(DEAD)
    return invite


def _store(
    tenant: Tenant,
    invite_id: int,
    package: str,
    plug: GuestConnectPlug,
    code: str,
    request: HttpRequest,
) -> list[dict[str, str]]:
    """Koppel op slot; geeft de keuzelijst als de administratie nog gekozen moet worden.

    Drie stappen (koude blik 4 dec 2026, 1): het slot vastleggen, dan koppelen buiten een
    transactie (de tokenketen gebruikt een eigen verbinding en zou anders op ons eigen slot
    wachten), en daarna de code opnieuw toetsen. Mislukt het, dan gaan sleutels en slot weg.
    """
    from orders.services.accounting_disconnect import release_failed_coupling

    with transaction.atomic():
        invite = _alive(tenant, invite_id)
        config, _created = AccountingConfig.objects.select_for_update().get_or_create(
            tenant=tenant, defaults={"provider": package}
        )
        reason = refusal(tenant, invite)
        if reason:
            raise ConnectRefused(reason)
        config.provider = package
        # Het slot staat erop en is vastgelegd vóór de koppeling iets bewaart (V6a).
        config.approval_pending = True
        config.save()
    try:
        activated = plug.connect(config, code, request)
        # De lijst van het kantoor gaat nooit mee in de koppeling, ook niet als er al gekozen is.
        choices = plug.take_choices(config)
        config.save()
        with transaction.atomic():
            _alive(tenant, invite_id)
    except ConnectRefused:
        release_failed_coupling(config)
        raise
    except Exception as exc:
        release_failed_coupling(config)
        raise ConnectRefused(FAILED) from exc
    log_activity(
        tenant=tenant,
        actor=None,
        action="accountant_connected",
        target_type="accountant_invite",
        target_id=invite.pk,
        target_label="Boekhoudwizard: boekhouder koppelde het pakket, wacht op de eigenaar",
        request=request,
    )
    return [] if activated else choices
