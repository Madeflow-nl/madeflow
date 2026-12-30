"""Eén plek voor elke aanroep naar Exact Online.

Regels (proefondervindelijk vastgesteld, zie docs/features/exact-koppeling.md):
- 429 heeft geen Retry-After; wacht tot ``X-RateLimit-Minutely-Reset`` en probeer één keer.
- 4xx nooit herkansen: tien fouten per uur per endpoint blokkeert de sleutel.
- 500 met een tekst is een invoerfout ("Verplicht: Dagboek"), geen storing.
- ``d`` is een lijst (met $top) of een object met ``results`` (zonder).
- Tussen 04:00 en 04:30 is de API dicht.
- "Niet bereikbaar" bestaat in twee soorten (ADR-0021 regel 4): aantoonbaar niet verstuurd
  (``ExactNotSent``) en verstuurd zonder antwoord (``ExactNoAnswer``). Alleen na de tweede kan
  er iets geboekt zijn.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

import requests
from django.core.cache import cache
from django.utils import timezone
from django.utils.html import strip_tags
from urllib3.exceptions import NewConnectionError

from core.exceptions import AccountingSyncError
from orders.services.accounting_oauth import get_valid_token

logger = logging.getLogger(__name__)

EXACT_API_BASE = "https://start.exactonline.nl/api/v1"
MAX_WAIT_SECONDS = 65
MAX_ERROR_TEXT = 300
_DIVISION_IN_URL = re.compile(r"/api/v1/(\d+)/")
_sleep = time.sleep


class ExactRateLimited(AccountingSyncError):
    """Limiet bereikt en wachten helpt nu niet (daglimiet, of twee keer 429)."""


class ExactUnavailable(AccountingSyncError):
    """Exact is niet bereikbaar: netwerk, time-out, onderhoud of storing. Later opnieuw."""


class ExactNotSent(ExactUnavailable):
    """Aantoonbaar niet verstuurd: onderhoud, of er kwam geen verbinding tot stand."""


class ExactNoAnswer(ExactUnavailable):
    """Verstuurd zonder inhoudelijk antwoord: time-out, verbroken verbinding, lege serverfout."""


class ExactRejected(AccountingSyncError):
    """Exact weigerde het verzoek (4xx of invoerfout). Niet herkansen."""


class ExactUnreadable(ExactRejected):
    """Een geslaagd antwoord zonder leesbare inhoud: na aanmaken is onbekend of het er staat."""


def get_headers(config: Any) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {get_valid_token(config)}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def get_division(config: Any) -> str:
    division = (config.credentials or {}).get("division", "")
    if not division:
        raise AccountingSyncError("Exact Online division niet geconfigureerd")
    return str(division)


def api_url(config: Any, path: str) -> str:
    return f"{EXACT_API_BASE}/{get_division(config)}/{path}"


def in_maintenance_window() -> bool:
    now = timezone.localtime(timezone.now())
    return now.hour == 4 and now.minute < 30


def rate_state(division: str) -> dict[str, int]:
    """Laatst bekende stand van de limieten voor deze administratie (leeg = onbekend)."""
    state: dict[str, int] = cache.get(f"exact_rate:{division}") or {}
    return state


def _remember_rate(url: str, headers: Any) -> None:
    match = _DIVISION_IN_URL.search(url)
    if not match:
        return
    state: dict[str, int] = {}
    for key, name in (
        ("minutely_remaining", "X-RateLimit-Minutely-Remaining"),
        ("minutely_reset_ms", "X-RateLimit-Minutely-Reset"),
        ("daily_remaining", "X-RateLimit-Remaining"),
        ("daily_reset_ms", "X-RateLimit-Reset"),
    ):
        value = str(headers.get(name, ""))
        if value.isdigit():
            state[key] = int(value)
    if state:
        cache.set(f"exact_rate:{match.group(1)}", state, 3600)


def _wait_seconds(headers: Any) -> float | None:
    """Seconden tot de minuutlimiet vrijkomt; None als wachten geen zin heeft."""
    if str(headers.get("X-RateLimit-Remaining", "")) == "0":
        return None
    reset = str(headers.get("X-RateLimit-Minutely-Reset", ""))
    if not reset.isdigit():
        return None
    wait = int(reset) / 1000 - timezone.now().timestamp() + 1
    return max(wait, 0) if wait <= MAX_WAIT_SECONDS else None


def _never_connected(exc: BaseException) -> bool:
    """Kwam er aantoonbaar geen verbinding tot stand (naam onbekend, poort dicht)?

    Bij twijfel ``False``: een verbinding die halverwege wegvalt kan het verzoek al hebben
    afgeleverd.
    """
    seen: BaseException | None = exc
    for _ in range(5):
        if seen is None or isinstance(seen, NewConnectionError):
            return seen is not None
        inner = getattr(seen, "reason", None) or (seen.args[0] if seen.args else None)
        seen = inner if isinstance(inner, BaseException) else None
    return False


def _send(
    method: str, url: str, headers: dict[str, str], json_data: dict[str, Any] | None
) -> requests.Response:
    try:
        resp = requests.request(method, url, headers=headers, json=json_data, timeout=30)
    except requests.ConnectTimeout as e:
        raise ExactNotSent("Exact Online niet bereikbaar (geen verbinding)") from e
    except requests.Timeout as e:
        raise ExactNoAnswer("Exact Online gaf geen antwoord (time-out)") from e
    except requests.RequestException as e:
        kind = ExactNotSent if _never_connected(e) else ExactNoAnswer
        raise kind(f"Exact Online niet bereikbaar: {type(e).__name__}") from e
    _remember_rate(url, resp.headers)
    return resp


def raw_request(
    method: str, url: str, headers: dict[str, str], json_data: dict[str, Any] | None = None
) -> requests.Response:
    """Eén aanroep; alleen bij 429 één herkansing na het wachtmoment uit de kopregel."""
    if in_maintenance_window():
        raise ExactNotSent("Exact Online is tussen 04:00 en 04:30 in onderhoud")
    resp = _send(method, url, headers, json_data)
    if resp.status_code != 429:
        return resp
    wait = _wait_seconds(resp.headers)
    if wait is None:
        raise ExactRateLimited("Exact Online limiet bereikt (429)", status_code=429)
    logger.info("exact_rate_limit_wait", extra={"seconds": round(wait)})
    _sleep(wait)
    resp = _send(method, url, headers, json_data)
    if resp.status_code == 429:
        raise ExactRateLimited("Exact Online rate limit na retry (429)", status_code=429)
    return resp


def _error_text(resp: requests.Response) -> str:
    try:
        body = resp.json()
        text = body["error"]["message"]["value"] if "message" in body["error"] else ""
    except (ValueError, KeyError, TypeError):
        text = ""
    return strip_tags(str(text)).strip()[:MAX_ERROR_TEXT]


def checked(resp: requests.Response) -> requests.Response:
    """Laat 2xx door; vertaalt de rest naar een fout die zegt of herkansen zin heeft."""
    status = resp.status_code
    if 200 <= status < 300:
        return resp
    text = _error_text(resp)
    if status >= 500 and not text:
        raise ExactNoAnswer(f"Exact Online storing (HTTP {status})", status_code=status)
    raise ExactRejected(
        f"Exact Online: {text or f'verzoek geweigerd (HTTP {status})'}", status_code=status
    )


def _call(config: Any, method: str, url: str, payload: dict[str, Any] | None = None) -> Any:
    resp = checked(raw_request(method, url, get_headers(config), payload))
    if not resp.text:
        return None
    try:
        return resp.json()
    except ValueError as e:
        raise ExactUnreadable("Exact Online gaf een onleesbaar antwoord") from e


def rows_of(body: Any) -> tuple[list[dict[str, Any]], str]:
    """Rijen en vervolglink uit beide responsvormen."""
    d = (body or {}).get("d")
    if isinstance(d, list):
        return d, ""
    if isinstance(d, dict) and isinstance(d.get("results"), list):
        return d["results"], str(d.get("__next") or "")
    raise ExactRejected("Exact Online gaf een onverwachte respons")


def get_page(config: Any, url: str) -> tuple[list[dict[str, Any]], str]:
    """Eén pagina op een volledig adres, met de vervolglink (leeg als het de laatste is)."""
    return rows_of(_call(config, "GET", url))


def get_rows(config: Any, path: str) -> list[dict[str, Any]]:
    """Alle rijen, alle pagina's. Een vervolglink buiten de eigen administratie wordt geweigerd."""
    url, prefix, rows = api_url(config, path), api_url(config, ""), []
    while url:
        page, url = rows_of(_call(config, "GET", url))
        rows.extend(page)
        if url and not url.startswith(prefix):
            raise ExactRejected("Exact Online verwees naar een andere administratie")
    return rows


def get_rows_or_no_access(config: Any, path: str, probe_path: str) -> list[dict[str, Any]]:
    """Als ``get_rows``, maar een lege lijst telt pas als de proef-aanroep wel rijen geeft.

    Exact geeft bij ontbrekend leesrecht HTTP 200 met een lege lijst. "Leeg" is dus geen
    bewijs dat iets niet bestaat.
    """
    rows = get_rows(config, path)
    if not rows and not get_rows(config, probe_path):
        raise ExactRejected(
            "Exact Online geeft niets terug; controleer de rechten van de koppeling"
        )
    return rows


def get_body(config: Any, path: str) -> Any:
    """Eén GET binnen de eigen administratie, het antwoord zoals Exact het geeft (voor functies)."""
    return _call(config, "GET", api_url(config, path))


APPROVAL_PENDING = (
    "De eigenaar moet de administratie nog bevestigen; tot dan gaat er niets naar Exact Online."
)


def _refuse_unapproved(config: Any) -> None:
    """Laatste slot (V6): elke schrijfactie weigert tot de eigenaar de administratie bevestigt.

    Staat hier en niet alleen in ``get_accounting_config``, zodat geen enkel pad het overslaat.
    """
    if getattr(config, "approval_pending", False) is True:
        raise ExactRejected(APPROVAL_PENDING)


def post(config: Any, path: str, payload: dict[str, Any], id_field: str = "ID") -> str:
    """Maak aan en geef het id terug. Een geslaagde respons zonder id is een fout."""
    _refuse_unapproved(config)
    body = _call(config, "POST", api_url(config, path), payload)
    new_id = str(((body or {}).get("d") or {}).get(id_field) or "")
    if not new_id:
        raise ExactUnreadable(f"Exact Online gaf geen {id_field} terug na aanmaken")
    return new_id


def put(config: Any, path: str, payload: dict[str, Any]) -> None:
    _refuse_unapproved(config)
    _call(config, "PUT", api_url(config, path), payload)


def delete(config: Any, path: str) -> None:
    _refuse_unapproved(config)
    _call(config, "DELETE", api_url(config, path))
