"""Tokens van Exact Online: één keten per Exact-gebruiker, gedeeld door alle zaken die hij koppelde.

Regels (proef 21 nov 2026 en de documentatie van Exact, zie docs/features/exact-koppeling.md):
- Toegangstoken 600 s geldig; verversen mag pas vanaf 570 s. Eerder geeft HTTP 400
  "access_token not expired". Dat is geen verbroken koppeling en telt wel mee voor de
  foutenlimiet van Exact, dus we proberen het niet.
- Elke verversing geeft een nieuwe refresh-token; de oude vervalt. Daarom: verversen onder een
  rij-slot, en het nieuwe paar opslaan vóór het gebruikt wordt.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from core.exceptions import AccountingConnectionError, AccountingSyncError
from core.logging import get_logger
from orders.models import ExactTokenChain
from orders.services.accounting_credentials import get_secret, set_secret

if TYPE_CHECKING:
    from orders.models import AccountingConfig

logger = get_logger(__name__)

EXACT_TOKEN_URL = "https://start.exactonline.nl/api/oauth2/token"
REFRESH_AFTER_SECONDS = 570
# Eigen verbinding naar dezelfde database: het verversen commit los van een lopende transactie
# (bijv. de betaalwebhook). Rolt die terug, dan blijft het nieuwe paar staan; Exact heeft het oude
# dan al ingetrokken. Zie settings.base.with_token_alias.
TOKEN_DB = "tokens"


def _token_db() -> str:
    """De verbinding voor het verversen; in tests ``default`` (EXACT_TOKENS_ON_DEFAULT), omdat een
    losse verbinding de nog niet vastgelegde testgegevens niet ziet."""
    return "default" if getattr(settings, "EXACT_TOKENS_ON_DEFAULT", False) else TOKEN_DB


RECONNECT = "Koppeling met Exact Online verlopen - koppel opnieuw via Instellingen"


def _age(chain: ExactTokenChain) -> float:
    if chain.obtained_at is None:
        return float("inf")
    return (timezone.now() - chain.obtained_at).total_seconds()


def _store(chain: ExactTokenChain, access_token: str, refresh_token: str) -> None:
    tokens: dict[str, Any] = {}
    set_secret(tokens, "access_token", access_token)
    set_secret(tokens, "refresh_token", refresh_token)
    chain.tokens = tokens
    chain.obtained_at = timezone.now()
    chain.save(update_fields=["tokens", "obtained_at", "updated_at"])


def store_from_authorization(
    config: AccountingConfig, access_token: str, refresh_token: str, exact_user_id: str
) -> None:
    """Leg het tokenpaar uit een geslaagde autorisatie vast en hang de keten aan deze koppeling.

    Alleen aanroepen vanuit de koppelflow van de tenant zelf: wie hier komt heeft net bij Exact
    ingelogd als deze gebruiker.
    """
    # audit: geen gebruikersactie - technische tokenopslag; het koppelen zelf wordt in de koppelflow gelogd
    if not (access_token and refresh_token and exact_user_id):
        raise AccountingSyncError("Exact Online gaf geen volledig tokenpaar of gebruiker terug")
    with transaction.atomic():
        chain, _ = ExactTokenChain.objects.select_for_update().get_or_create(
            exact_user_id=exact_user_id
        )
        _store(chain, access_token, refresh_token)
        config.exact_token_chain = chain
        config.save(update_fields=["exact_token_chain", "updated_at"])
        from orders.services.accounting_connection_notice import close_broken

        # De keten is gedeeld: elke zaak die eraan hangt heeft nu weer toegang.
        chain.configs.filter(last_error=RECONNECT).update(last_error="")
        for coupled in chain.configs.select_related("tenant"):
            close_broken(coupled.tenant)


def release(config: AccountingConfig) -> None:
    """Maak de koppeling los van de keten; de laatste gebruiker wist de tokens."""
    # audit: geen gebruikersactie - technische tokenopslag; het ontkoppelen zelf is de gebruikersactie
    chain = config.exact_token_chain
    if chain is None:
        return
    config.exact_token_chain = None
    config.save(update_fields=["exact_token_chain", "updated_at"])
    if not chain.configs.exists():
        chain.delete()


class _NeedsReconnect(Exception):
    """De refresh-token is op of geweigerd; buiten de transactie afhandelen."""

    def __init__(self, status_code: int | None = None) -> None:
        super().__init__()
        self.status_code = status_code


def token_for(config: AccountingConfig) -> str:
    """Geldig toegangstoken voor deze koppeling; ververst zo nodig, onder een slot per keten."""
    # audit: geen gebruikersactie - tokens verversen is systeemwerk
    if config.exact_token_chain_id is None:
        raise AccountingConnectionError(RECONNECT)
    try:
        with transaction.atomic(using=_token_db()):
            chain = (
                ExactTokenChain.objects.using(_token_db())
                .select_for_update()
                .get(pk=config.exact_token_chain_id)
            )
            access = get_secret(chain.tokens, "access_token")
            if access and _age(chain) < REFRESH_AFTER_SECONDS:
                return access
            return _refresh(chain) or access
    except _NeedsReconnect as e:
        # Buiten de transactie, anders rolt de melding mee terug met de mislukte poging.
        from orders.services.accounting_connection_notice import LOGIN_EXPIRED, report_broken

        config.last_error = RECONNECT
        config.save(update_fields=["last_error", "updated_at"])
        report_broken(config, LOGIN_EXPIRED)
        raise AccountingConnectionError(RECONNECT, status_code=e.status_code) from e


def keep_alive(tenant_slug: str | None = None) -> list[tuple[int, str, str]]:
    """De nachtelijke lichte aanroep: één per tokenketen (ADR-0021).

    De refresh-token vervalt na dertig dagen zonder verversing; een zaak die een maand dicht is
    zou dan opnieuw moeten koppelen. Eén kleine leesvraag per keten ververst het paar en toont
    meteen of de toegang er nog is. Gooit nooit: geeft per mislukte keten bakkerij-id, slug en
    reden terug, voor de nachtelijke melding.
    """
    # audit: geen gebruikersactie - systeemwerk in de nachtketen
    from orders.models import AccountingConfig
    from orders.services.providers import exact_client

    # tenant-unscoped: platformwerk over alle gekoppelde Exact-zaken, één aanroep per keten
    configs = AccountingConfig.objects.filter(
        provider="exact", exact_token_chain__isnull=False, tenant__is_demo=False
    )
    if tenant_slug:
        configs = configs.filter(tenant__slug=tenant_slug)
    failed: list[tuple[int, str, str]] = []
    seen: set[int] = set()
    for config in configs.select_related("tenant").order_by("pk"):
        chain_id = config.exact_token_chain_id
        if chain_id is None or chain_id in seen or not (config.credentials or {}).get("division"):
            continue
        seen.add(chain_id)
        try:
            exact_client.get_rows(config, "financial/Journals?$select=Code&$top=1")
        except Exception as exc:
            logger.error("exact_keep_alive_failed", tenant=config.tenant.slug, error=str(exc))
            failed.append(
                (
                    config.tenant_id,
                    config.tenant.slug,
                    f"De nachtelijke aanroep naar Exact Online mislukte: {exc}",
                )
            )
    return failed


def _refresh(chain: ExactTokenChain) -> str:
    """Ververs het paar. Geeft "" terug als Exact zegt dat het huidige token nog geldig is."""
    refresh_token = get_secret(chain.tokens, "refresh_token")
    if not refresh_token:
        raise _NeedsReconnect
    try:
        resp = requests.post(
            EXACT_TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "client_id": getattr(settings, "EXACT_CLIENT_ID", ""),
                "client_secret": getattr(settings, "EXACT_CLIENT_SECRET", ""),
                "refresh_token": refresh_token,
            },
            timeout=15,
        )
    except requests.RequestException as e:
        raise AccountingSyncError(
            f"Exact Online token verversen lukte niet: {type(e).__name__}"
        ) from e
    if resp.status_code == 200:
        data = resp.json()
        access = str(data.get("access_token") or "")
        if not access:
            raise AccountingSyncError("Exact Online gaf geen toegangstoken terug")
        _store(chain, access, str(data.get("refresh_token") or refresh_token))
        logger.info("exact_token_refreshed", chain=chain.pk)
        return access
    if resp.status_code in (400, 401):
        if "not expired" in resp.text.lower():
            logger.info("exact_token_refresh_too_early", chain=chain.pk)
            return ""
        raise _NeedsReconnect(resp.status_code)
    raise AccountingSyncError(
        f"Exact Online token verversen mislukt: HTTP {resp.status_code}",
        status_code=resp.status_code,
    )
