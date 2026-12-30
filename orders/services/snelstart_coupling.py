"""Koppelen met SnelStart via de activatielink en de webhook (vereist voor de certificering).

Bron: pagina "oAuth Authenticatie" van het ontwikkelaarsportaal (gelezen 24 nov 2026).

1. De bakker klikt in MadeFlow op koppelen: ``activation_url`` maakt een eenmalige code
   (``referenceKey``) die bij deze bakkerij hoort en stuurt naar
   ``web.snelstart.nl/couplings/activate/{appShortName}``.
2. Na "koppeling instellen" POST SnelStart ``{KoppelSleutel, ActionType, ReferenceKey}`` naar
   onze webhook. ``handle_webhook`` zoekt de bakkerij op via de code en koppelt.
3. ``Regenerate`` vervangt de sleutel, ``Delete`` zet de koppeling uit.

Beveiliging: SnelStart tekent de webhook niet. De code is daarom het enige bewijs:
``<bakkerij-id>.<willekeurig geheim>``; alleen MadeFlow kent het geheim (32 bytes) en bewaart het. ``Create`` geldt alleen voor
de openstaande nonce en binnen een uur; ``Regenerate`` en ``Delete`` alleen voor de nonce van de
koppeling die er nu ligt. Een vreemde of oude code doet niets.
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from core.exceptions import AccountingSyncError
from core.logging import get_logger
from core.services.activity_log import log_activity
from orders.models import AccountingConfig
from orders.services.accounting_credentials import get_secret, set_secret
from orders.services.providers.snelstart_provider import SnelStartProvider

logger = get_logger(__name__)

# Dit is de module van SnelStart zelf, geen tak in de gedeelde laag (ADR-0022).
PROVIDER = SnelStartProvider.name
ACTIVATE_BASE = "https://web.snelstart.nl/couplings/activate/"
PENDING_KEY = "snelstart_pending_ref"
COUPLED_KEY = "snelstart_coupled_ref"
ADMIN_KEY = "selected_admin_id"
PENDING_SECONDS = 3600
# SnelStart probeert een melding niet opnieuw: komt de Create te laat, dan denkt SnelStart dat hij
# gekoppeld is en MadeFlow niet. De bakker ziet dan wat te doen.
LATE_CREATE = (
    "De koppeling in SnelStart kwam te laat binnen. Verwijder de koppeling MadeFlow in SnelStart"
    " en koppel daarna opnieuw."
)

CREATE, REGENERATE, DELETE = "Create", "Regenerate", "Delete"

# De scopes die MadeFlow van SnelStart vraagt, per operatie vastgesteld uit de OpenAPI-beschrijving
# van de B2B-API v2 (docs/plans/PLAN_SNELSTART_SCOPE_AKKOORD.md). De klant geeft hier akkoord op
# voordat hij naar SnelStart gaat; dezelfde lijst gaat mee in de certificering.
SCOPES: tuple[str, ...] = (
    "settings:read",
    "boekhouden:read",
    "boekhouden:write",
    "documenten:read",
    "documenten:write",
    "kas:read",
    "kas:write",
    "relaties:read",
    "relaties:write",
    "memoriaal:write",
    "orders:read",
)


@dataclass(frozen=True)
class WebhookOutcome:
    """Wat de webhook deed. ``code`` is voor het log; de afzender krijgt altijd hetzelfde."""

    code: str
    tenant_id: int | None = None


def app_short_name() -> str:
    return str(getattr(settings, "SNELSTART_APP_SHORTNAME", "") or "")


def activation_url(
    tenant: Any,
    success_url: str,
    *,
    scopes_akkoord: bool,
    actor: Any = None,
    request: Any = None,
) -> str:
    """Leg een eenmalige code vast voor deze bakkerij en geef de activatielink van SnelStart.

    Weigert zonder akkoord van de klant op ``SCOPES`` (eis van SnelStart voor de certificering)
    en als de bakkerij al met een ander pakket gekoppeld is: eerst ontkoppelen.
    """
    if not scopes_akkoord:
        raise AccountingSyncError(
            str(_("Vink eerst aan dat je MadeFlow deze toegang tot SnelStart geeft."))
        )
    short = app_short_name()
    if not short or not settings.SNELSTART_PRIMARY_KEY:
        raise AccountingSyncError(
            "SnelStart-koppeling is nog niet beschikbaar. Neem contact op met MadeFlow."
        )
    with transaction.atomic():
        config, _created = AccountingConfig.objects.select_for_update().get_or_create(
            tenant=tenant, defaults={"provider": PROVIDER, "is_active": False}
        )
        if config.is_active and config.provider != PROVIDER:
            raise AccountingSyncError(
                f"Je bent gekoppeld met {config.get_provider_display()}. Ontkoppel eerst."
            )
        # Een niet-actieve koppeling met een ander pakket wordt nu een SnelStart-koppeling in
        # wording; de webhook zoekt alleen SnelStart-koppelingen.
        config.provider = PROVIDER
        nonce = secrets.token_urlsafe(32)
        creds: dict[str, Any] = dict(config.credentials or {})
        creds[PENDING_KEY] = {"nonce": nonce, "at": int(time.time())}
        config.credentials = creds
        config.save(update_fields=["provider", "credentials", "updated_at"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="accounting_snelstart_activate",
        target_type="AccountingConfig",
        target_id=config.pk,
        target_label="SnelStart",
        changes={"scopes_akkoord": True, "scopes": list(SCOPES)},
        request=request,
    )
    reference = f"{tenant.pk}.{nonce}"
    query = urlencode({"referenceKey": reference, "successUrl": success_url})
    return f"{ACTIVATE_BASE}{short}?{query}"


def _parse_reference(reference: str) -> tuple[int, str] | None:
    """Bakkerij-id en geheim uit de code; None als de vorm niet klopt (het geheim wordt pas
    tegen de bewaarde waarde gelegd)."""
    tenant_part, _, nonce = reference.partition(".")
    if not tenant_part.isdigit() or len(nonce) < 20 or len(reference) > 500:
        return None
    return int(tenant_part), nonce


def _choices_to_keep(config: AccountingConfig) -> dict[str, Any]:
    """Wat bij opnieuw koppelen met dezelfde administratie blijft staan (3 dec 2026).

    De inrichting, en de grens en keuze van de dagen van tussendoor: zonder die grens zou de
    nachtrun dagen sturen die de boekhouder al met de hand boekte. Na ontkoppelen is dit leeg.
    """
    from orders.services import accounting_reconnect_gap as gap
    from orders.services.providers import snelstart_setup as ss

    creds = config.credentials or {}
    keys = (ADMIN_KEY, ss.SETUP_KEY, "ledger_accounts_mapping", gap.GAP_KEY, gap.SELF_KEY)
    return {key: creds[key] for key in keys if key in creds}


def _fill_setup_lists(creds: dict[str, Any], metadata: dict[str, Any]) -> None:
    """Keuzelijsten van de inrichting meteen vullen, zonder extra aanroep.

    Zonder dit zag een bakker na het koppelen lege lijsten tot "Lijsten verversen uit SnelStart"
    (rondgang 1 dec 2026). Lege lijsten laten een bestaande cache staan, zoals ``fetch_lists``.
    """
    from orders.services.providers import snelstart_setup as ss

    journals = [ss._journal_row(r) for r in metadata.get("journals") or [] if r.get("id")]
    accounts = [ss._account_row(r) for r in metadata.get("ledger_accounts") or [] if r.get("id")]
    if journals and accounts:
        creds[ss.JOURNALS_KEY], creds[ss.ACCOUNTS_KEY] = journals, accounts


def connect_with_key(
    config: AccountingConfig,
    client_key: str,
    *,
    via: str = "maatwerksleutel",
    actor: Any = None,
    request: Any = None,
) -> dict[str, Any]:
    """Koppel met deze sleutel: lijsten ophalen en de koppeling aanzetten. Gedeeld door de
    sleutel-invoer en de webhook. Faalt het ophalen, dan blijft de koppeling uit. Dezelfde
    administratie: de inrichting blijft staan; een andere administratie wist haar."""
    from orders.services.accounting_connection_notice import close_broken
    from orders.services.accounting_reconnect_gap import mark_gap, reconnecting
    from orders.services.accounting_snelstart_setup import fetch_metadata
    from orders.views.accounting_oauth import _auto_match_ledger_accounts

    # Na ontkoppelen wachten de dagen van tussendoor op de bakker (koude blik 6k, keuze 2a).
    was_off = reconnecting(config, (PENDING_KEY, COUPLED_KEY))
    creds: dict[str, Any] = {
        k: v for k, v in (config.credentials or {}).items() if k in (PENDING_KEY, COUPLED_KEY)
    }
    kept = _choices_to_keep(config)
    creds.update(kept)
    set_secret(creds, "primary_key", settings.SNELSTART_PRIMARY_KEY)
    set_secret(creds, "client_key", client_key)
    config.provider = PROVIDER
    config.credentials = creds
    config.save()
    try:
        metadata = fetch_metadata(config)
    except AccountingSyncError as e:
        config.is_active = False
        config.last_error = str(e)
        config.save(update_fields=["is_active", "last_error", "updated_at"])
        raise
    creds = dict(config.credentials or {})
    administrations = metadata["administrations"]
    if str(kept.get(ADMIN_KEY) or "") not in {str(a.get("id", "")) for a in administrations}:
        for key in kept:
            creds.pop(key, None)
    creds["administrations_cache"] = administrations
    creds["tax_rates_cache"] = metadata["tax_rates"]
    creds["ledger_accounts_cache"] = metadata["ledger_accounts"]
    creds["metadata_fetched_at"] = timezone.now().isoformat()
    _fill_setup_lists(creds, metadata)
    if len(administrations) == 1:
        creds[ADMIN_KEY] = str(administrations[0].get("id", ""))
    if was_off:
        mark_gap(config, creds, actor=actor, request=request)
    config.credentials = creds
    config.is_active = True
    config.last_error = ""
    _auto_match_ledger_accounts(
        config.tenant, config, metadata["ledger_accounts"], key_field="nummer", value_field="id"
    )
    config.save(update_fields=["credentials", "is_active", "last_error", "updated_at"])
    close_broken(config.tenant)
    log_activity(
        tenant=config.tenant,
        actor=actor,
        action="accounting_snelstart_connected",
        target_type="AccountingConfig",
        target_id=config.pk,
        target_label="SnelStart",
        changes={"via": via, "administration": str(creds.get("selected_admin_id") or "")},
        request=request,
    )
    return metadata


def can_retry(config: AccountingConfig) -> bool:
    """Kwam de Create binnen maar mislukte het koppelen? Dan ligt de sleutel er al.

    SnelStart stuurt de melding maar één keer; zonder deze weg zou SnelStart gekoppeld denken en
    MadeFlow niet.
    """
    creds = config.credentials or {}
    return (
        config.provider == PROVIDER
        and not config.is_active
        and bool(creds.get(COUPLED_KEY))
        and bool(get_secret(creds, "client_key"))
    )


def retry_connect(
    config: AccountingConfig, *, actor: Any = None, request: Any = None
) -> dict[str, Any]:
    """Koppel opnieuw met de sleutel die de mislukte Create al bracht."""
    if not can_retry(config):
        raise AccountingSyncError(
            str(_("Er is geen mislukte SnelStart-koppeling om opnieuw te proberen."))
        )
    key = get_secret(config.credentials, "client_key")
    return connect_with_key(config, key, via="herstel", actor=actor, request=request)


def _create(config: AccountingConfig, nonce: str, key: str) -> str:
    pending = (config.credentials or {}).get(PENDING_KEY) or {}
    if not pending or not secrets.compare_digest(str(pending.get("nonce") or ""), nonce):
        return "unknown_reference"
    if time.time() - int(pending.get("at") or 0) > PENDING_SECONDS:
        config.last_error = LATE_CREATE
        config.save(update_fields=["last_error", "updated_at"])
        return "expired_reference"
    creds = dict(config.credentials or {})
    creds.pop(PENDING_KEY, None)
    creds[COUPLED_KEY] = nonce
    config.credentials = creds
    try:
        connect_with_key(config, key, via="webhook")
    except AccountingSyncError:
        logger.exception("snelstart_webhook_connect_failed", extra={"tenant": config.tenant_id})
        return "connect_failed"
    return "connected"


def _matches_coupled(config: AccountingConfig, nonce: str) -> bool:
    coupled = str((config.credentials or {}).get(COUPLED_KEY) or "")
    return bool(coupled) and secrets.compare_digest(coupled, nonce)


def _regenerate(config: AccountingConfig, nonce: str, key: str) -> str:
    if not _matches_coupled(config, nonce):
        return "unknown_reference"
    creds = dict(config.credentials or {})
    set_secret(creds, "client_key", key)
    set_secret(creds, "bearer_token", "")
    creds["bearer_token_expires_at"] = 0
    config.credentials = creds
    config.save(update_fields=["credentials", "updated_at"])
    return "key_replaced"


def _delete(config: AccountingConfig, nonce: str) -> str:
    if not _matches_coupled(config, nonce):
        return "unknown_reference"
    from orders.services.accounting_connection_notice import REMOVED_IN_PACKAGE, report_broken

    report_broken(config, REMOVED_IN_PACKAGE)
    creds = dict(config.credentials or {})
    set_secret(creds, "client_key", "")
    set_secret(creds, "bearer_token", "")
    creds.pop(COUPLED_KEY, None)
    config.credentials = creds
    config.is_active = False
    config.last_error = "De koppeling is in SnelStart verwijderd."
    config.save(update_fields=["credentials", "is_active", "last_error", "updated_at"])
    return "disconnected"


def handle_webhook(payload: Any) -> WebhookOutcome:
    """Verwerk één melding van SnelStart. Gooit nooit; de uitkomst is voor het log."""
    if not isinstance(payload, dict):
        return WebhookOutcome("bad_payload")
    key = str(payload.get("KoppelSleutel") or "")
    action = str(payload.get("ActionType") or "")
    parsed = _parse_reference(str(payload.get("ReferenceKey") or ""))
    if parsed is None:
        return WebhookOutcome("unknown_reference")
    tenant_id, nonce = parsed
    if action not in (CREATE, REGENERATE, DELETE) or (action != DELETE and not key):
        return WebhookOutcome("bad_payload", tenant_id)
    with transaction.atomic():
        config = (
            AccountingConfig.objects.select_for_update()
            .select_related("tenant")
            .filter(tenant_id=tenant_id, provider=PROVIDER)
            .first()
        )
        if config is None:
            return WebhookOutcome("unknown_reference", tenant_id)
        if action == CREATE:
            code = _create(config, nonce, key)
        elif action == REGENERATE:
            code = _regenerate(config, nonce, key)
        else:
            code = _delete(config, nonce)
    if code in ("key_replaced", "disconnected"):
        log_activity(
            tenant=config.tenant,
            actor=None,
            action=f"accounting_snelstart_{code}",
            target_type="AccountingConfig",
            target_id=config.pk,
            target_label="SnelStart",
            changes={"via": "webhook"},
        )
    return WebhookOutcome(code, tenant_id)
