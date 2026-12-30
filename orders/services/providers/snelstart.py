"""SnelStart provider — verkoopboekingen pushen.

API docs: https://b2bapi-developer.snelstart.nl/
Base URL: https://b2bapi.snelstart.nl/v2/
Auth: Ocp-Apim-Subscription-Key header + Bearer token via client key.
SnelStart maakt verkoopBOEKINGEN, geen facturen (API-beperking).
"""

from __future__ import annotations

import logging
import time
from typing import Any

import requests
from django.conf import settings

from core.exceptions import AccountingConnectionError, AccountingSyncError
from orders.services.accounting_credentials import get_secret, set_secret
from orders.services.providers._escape import odata_literal, query_param
from orders.services.providers._recipient import parse_recipient_snapshot

logger = logging.getLogger(__name__)

SNELSTART_API_BASE = "https://b2bapi.snelstart.nl/v2"
SNELSTART_TOKEN_URL = "https://auth.snelstart.nl/b2b/token"

# SnelStart bearer-tokens hebben ~1u TTL. We cachen 55 min (marge) en refetchen
# proactief zodra er <60s rest; een server-side 401 wordt los daarvan via
# _request_with_retry afgevangen.
_TOKEN_TTL_SECONDS = 3300  # 55 minuten
_TOKEN_REFRESH_MARGIN = 60  # refetch zodra expires_at - now hieronder zakt

# Staat op de koppelkaart zolang de auth-server de koppelsleutel weigert (400 of 401).
KEY_REFUSED = "SnelStart accepteert de koppelsleutel niet meer. Koppel opnieuw."

# Tolerantie bij het matchen van een MadeFlow-tarief op een SnelStart btwPercentage.
_VAT_RATE_TOLERANCE = 0.01


def _get_headers(config: Any) -> dict[str, str]:
    """Build auth headers for SnelStart API."""
    creds = config.credentials or {}
    # De sleutel van het platform wint van de kopie bij de koppeling: vernieuwt SnelStart hem, dan
    # hoeft niet elke bakkerij opnieuw te koppelen.
    primary_key = settings.SNELSTART_PRIMARY_KEY or get_secret(creds, "primary_key")
    bearer = get_secret(creds, "bearer_token")
    expires_at = int(creds.get("bearer_token_expires_at", 0) or 0)

    if not primary_key:
        raise AccountingSyncError("SnelStart primary_key niet geconfigureerd")
    if not bearer or expires_at - int(time.time()) < _TOKEN_REFRESH_MARGIN:
        bearer = _fetch_bearer_token(config)

    return {
        "Ocp-Apim-Subscription-Key": primary_key,
        "Authorization": f"Bearer {bearer}",
        "Content-Type": "application/json",
    }


def _counted(
    config: Any, method: str, url: str, *, timeout: int, **kwargs: Any
) -> requests.Response:
    """Eén HTTP-aanroep naar SnelStart, geteld voor de certificering (``snelstart_calls``)."""
    from orders.services.providers import snelstart_calls

    try:
        resp = requests.request(method, url, timeout=timeout, **kwargs)
    except requests.RequestException:
        snelstart_calls.record(config, None, endpoint=snelstart_calls.endpoint_of(method, url))
        raise
    limited = resp.status_code == 403 and "quota" in (resp.text or "").lower()
    snelstart_calls.record(
        config, resp.status_code, limited=limited, endpoint=snelstart_calls.endpoint_of(method, url)
    )
    return resp


def _note_key_refused(config: Any, status: int | None) -> None:
    """Zet de weigering op de kaart; een storing of limiet bij SnelStart zegt niets over de sleutel."""
    from orders.services.accounting_connection_notice import KEY_NOT_ACCEPTED, report_broken

    if status not in (400, 401):
        return
    if config.last_error != KEY_REFUSED:
        config.last_error = KEY_REFUSED
        config.save(update_fields=["last_error", "updated_at"])
    report_broken(config, KEY_NOT_ACCEPTED)


def _fetch_bearer_token(config: Any) -> str:
    """Haal een bearer token op bij de auth-server van SnelStart met de koppelsleutel.

    Volgens de ontwikkelaarsdocumentatie (pagina Authenticatie): POST naar
    ``auth.snelstart.nl/b2b/token`` met ``grant_type=clientkey`` en de sleutel in de body.
    Het antwoord is JSON met ``access_token`` en ``expires_in`` (seconden).
    """
    creds = config.credentials or {}
    client_key = get_secret(creds, "client_key")

    if not client_key:
        raise AccountingSyncError("SnelStart client_key niet geconfigureerd")

    try:
        resp = _counted(
            config,
            "POST",
            SNELSTART_TOKEN_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            data={"grant_type": "clientkey", "clientkey": client_key},
            timeout=15,
        )
        resp.raise_for_status()
    except requests.RequestException as e:
        status = getattr(getattr(e, "response", None), "status_code", None)
        _note_key_refused(config, status)
        # Geweigerd: dezelfde zin als op de kaart, zodat "Test verbinding" hem niet overschrijft.
        refused = status in (400, 401)
        message = KEY_REFUSED if refused else f"SnelStart bearer token ophalen mislukt: {e}"
        error = AccountingConnectionError if refused else AccountingSyncError
        raise error(message, status_code=status) from e
    try:
        body = resp.json()
        token = str(body["access_token"])
    except (ValueError, KeyError, TypeError) as e:
        raise AccountingSyncError("SnelStart gaf geen leesbaar token terug") from e
    try:
        lifetime = int(body.get("expires_in") or 0)
    except (TypeError, ValueError):
        lifetime = 0
    # Marge van vijf minuten onder wat SnelStart opgeeft; zonder opgave het oude vaste getal.
    ttl = max(lifetime - 300, 60) if lifetime else _TOKEN_TTL_SECONDS
    set_secret(creds, "bearer_token", token)
    creds["bearer_token_expires_at"] = int(time.time()) + ttl
    config.credentials = creds
    if config.last_error == KEY_REFUSED:
        config.last_error = ""
    config.save(update_fields=["credentials", "last_error", "updated_at"])
    from orders.services.accounting_connection_notice import close_broken

    close_broken(config.tenant)
    return token


def _request_with_retry(
    method: str,
    url: str,
    headers: dict[str, str],
    config: Any,
    *,
    timeout: int = 30,
    **kwargs: Any,
) -> requests.Response:
    """Voer een SnelStart-request uit met 1x retry op 401 met verse token.

    Zelfde shape als Moneybird `_request_with_retry` (die op 429 retried). De TTL-
    check in `_get_headers` voorkomt de meeste verlopen-token-gevallen proactief;
    deze retry vangt een token dat server-side al ongeldig is (vroege invalidatie
    of een ge-spoofde `expires_at`). Tweede 401 -> `AccountingSyncError`, geen
    oneindige loop. De token-fetch zelf gaat NIET via deze helper (zou recursief zijn).
    """
    resp = _counted(config, method, url, headers=headers, timeout=timeout, **kwargs)
    if resp.status_code == 401:
        fresh = _fetch_bearer_token(config)
        headers = {**headers, "Authorization": f"Bearer {fresh}"}
        resp = _counted(config, method, url, headers=headers, timeout=timeout, **kwargs)
        if resp.status_code == 401:
            raise AccountingSyncError(
                "SnelStart authenticatie mislukt na token-refresh (401). "
                "Controleer de maatwerksleutel.",
                status_code=401,
            )
    return resp


def _normalize_rate_to_pct(rate: str) -> float:
    """Normaliseer een MadeFlow-tarief naar een percentage.

    MadeFlow levert het tarief soms als fractie ("0.09") en soms als percentage
    ("9.0"). Een waarde < 1 wordt als fractie behandeld (x100); 0.0 blijft 0.0.
    """
    value = float(rate)
    return value * 100 if 0 < value < 1 else value


def _map_vat_code(config: Any, rate: str) -> str:
    """Map een MadeFlow BTW-tarief naar de SnelStart `btwSoort` via de cache.

    De btwtarieven worden bij koppelen opgehaald en als `tax_rates_cache` plain
    in `credentials` bewaard (zie `accounting_snelstart_setup.fetch_metadata`).
    Fail-closed: geen cache of geen matchend tarief -> `AccountingSyncError`
    (geen stille fallback; er zijn geen live tenants om te ontzien).
    """
    cache = (config.credentials or {}).get("tax_rates_cache", [])
    if not cache:
        raise AccountingSyncError(
            "SnelStart BTW-tarieven niet gecachet — koppel de administratie opnieuw"
        )
    target = _normalize_rate_to_pct(rate)
    for tarief in cache:
        pct = tarief.get("btwPercentage")
        if pct is not None and abs(float(pct) - target) < _VAT_RATE_TOLERANCE:
            return str(tarief.get("btwSoort", ""))
    raise AccountingSyncError(
        f"BTW-tarief {rate} niet in SnelStart-cache — koppel de administratie opnieuw"
    )


def _find_relation_by_email(config: Any, email: str) -> str | None:
    """Zoek bestaande SnelStart-relatie op email. Returns relatie-id (guid) of None.

    None betekent alleen: SnelStart antwoordde en de relatie bestaat niet. Elk ander antwoord is
    een ``AccountingSyncError``.

    De email gaat als OData `$filter`-waarde mee. Single quotes worden volgens
    OData-conventie verdubbeld en de hele filter-expressie wordt ge-URL-encode
    (zie `_escape`), zodat `+`, spaties, quotes of injectie-pogingen de query niet
    kunnen breken.
    """
    headers = _get_headers(config)
    filter_expr = f"Email eq {odata_literal(email)}"
    url = f"{SNELSTART_API_BASE}/relaties?$filter={query_param(filter_expr)}"
    resp = _request_with_retry("GET", url, headers, config, timeout=15)
    if resp.status_code != 200:
        # Niet "niet gevonden": bij een limiet, quotum of storing weten we het niet, en dan
        # zou push_relation een tweede debiteur aanmaken (review 1 dec 2026).
        raise AccountingSyncError(
            f"SnelStart relatie opzoeken mislukt ({resp.status_code}); probeer het later opnieuw"
        )
    for relatie in resp.json():
        if str(relatie.get("email", "")).lower() == email.lower():
            return str(relatie["id"])
    return None


def push_relation(config: Any, recipient_data: dict[str, Any]) -> str:
    """Create-or-find SnelStart-relatie op email. Returns relatie-id (guid).

    GET-eerst dedup (zelfde patroon als Moneybird `push_contact`): bestaat de
    relatie al, dan hergebruiken we die en doen we geen POST. Fail-closed: zonder
    email kan geen afletterbare relatie worden aangemaakt, dus een expliciete
    fout in plaats van een stille `None` of een naamloze relatie.
    """
    parsed = parse_recipient_snapshot(recipient_data)
    email = parsed["email"]
    if not email:
        raise AccountingSyncError(
            "Geen email in klantgegevens — kan geen SnelStart-relatie aanmaken"
        )

    existing_id = _find_relation_by_email(config, email)
    if existing_id:
        return existing_id

    headers = _get_headers(config)
    payload = {
        "relatiesoort": ["Klant"],
        "naam": parsed["name"],
        "email": email,
    }
    resp = _request_with_retry(
        "POST",
        f"{SNELSTART_API_BASE}/relaties",
        headers,
        config,
        json=payload,
        timeout=30,
    )
    if resp.status_code not in (200, 201):
        raise AccountingSyncError(
            f"SnelStart relatie aanmaken mislukt: {resp.status_code} {resp.text[:200]}"
        )
    return str(resp.json().get("id", ""))


def push_daily_revenue(config: Any, export_dict: dict[str, Any]) -> str:
    """Push dagomzet als verkoopboeking naar SnelStart.

    Zelfde endpoint als facturen. Geen klantrelatie nodig.
    Negatieve bedragen voor correcties (SnelStart accepteert dit).

    Per categorie wordt het grootboek opgezocht in `credentials["ledger_accounts_mapping"]`
    (key = `ledger_category`, dezelfde mapping die Moneybird gebruikt). Fail-closed:
    ontbreekt de mapping voor een categorie, dan een expliciete fout met de
    categorie-naam (geen halve boeking). BTW-code via `_map_vat_code` (cache uit
    COMMIT_3), consistent met facturen; geen heuristische rate-bucketing meer.
    """
    headers = _get_headers(config)
    mapping = (config.credentials or {}).get("ledger_accounts_mapping", {})

    boekingsregels = []
    for cat in export_dict.get("category_breakdown", []):
        excl_vat = float(cat.get("excl_vat", 0))
        tax = float(cat.get("tax", 0))
        bedrag = excl_vat + tax
        category_name = cat.get("category_name", "Overig")
        ledger_category = str(cat.get("ledger_category", ""))

        grootboek_id = mapping.get(ledger_category)
        if not grootboek_id:
            raise AccountingSyncError(
                f"Configureer eerst de grootboek-rubriek voor categorie {category_name} "
                "in Facturatie-instellingen."
            )

        rate = round(abs(tax / excl_vat), 4) if excl_vat else 0
        boekingsregels.append(
            {
                "grootboekId": str(grootboek_id),
                "omschrijving": category_name,
                "bedrag": round(bedrag, 2),
                "btwBedrag": round(tax, 2),
                "btwSoort": _map_vat_code(config, str(rate)),
            }
        )

    payload = {
        "datum": export_dict.get("date", ""),
        "omschrijving": export_dict.get("description", "Dagomzet MadeFlow"),
        "boekingsregels": boekingsregels,
    }

    resp = _request_with_retry(
        "POST",
        f"{SNELSTART_API_BASE}/verkoopboekingen",
        headers,
        config,
        json=payload,
        timeout=30,
    )
    if resp.status_code not in (200, 201):
        raise AccountingSyncError(
            f"SnelStart dagomzet-boeking aanmaken mislukt: {resp.status_code} {resp.text[:200]}"
        )
    return str(resp.json().get("id", ""))


def test_connection(config: Any) -> bool:
    """Test of SnelStart credentials geldig zijn via het echo-endpoint.

    De API kent alleen ``/echo/{input}``; ``/echo`` zonder invoer geeft 404 (gemeten 1 dec 2026)
    en telde in de certificering als fout.
    """
    try:
        headers = _get_headers(config)
        resp = _request_with_retry(
            "GET",
            f"{SNELSTART_API_BASE}/echo/madeflow",
            headers,
            config,
            timeout=10,
        )
        return resp.status_code == 200
    except (AccountingSyncError, Exception):
        return False
