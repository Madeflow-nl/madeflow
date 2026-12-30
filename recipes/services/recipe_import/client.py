"""Smalle, mockbare client naar de Anthropic Messages-API (de parse-naad).

Praat via raw HTTP met `requests` - hetzelfde patroon als `platform_admin.scraper`
`ai_call_anthropic` - zodat er geen nieuwe SDK-dependency nodig is. Het model
(`claude-opus-4-8`, vision-capable) krijgt de bevroren prompt als system; we vragen
om pure JSON en parsen die ZELF. De structured-output `output_config` is bewust
losgelaten: het rijke recept-schema werd te groot voor de strict-output-grammar
(API-400 "compiled grammar is too large"). Daarom defensief extraheren + valideren
in de eigen laag. Fail-closed: zonder `ANTHROPIC_API_KEY` wordt er niets verstuurd.
"""

from __future__ import annotations

import json
import os
from typing import Any, Protocol

import requests

from recipes.services.recipe_import.prompt import FROZEN_PROMPT
from recipes.services.recipe_import.schema import ParseError

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
MODEL = "claude-opus-4-8"
# 32000: opus-4-8 kan tot 128K output, maar adaptive thinking DEELT het max_tokens-budget
# met de output - bij een dicht bestand verbruikt het denken anders alle tokens vóór de JSON
# (dan komt er geen text-block terug, alleen thinking). 32000 verdubbelt de ruimte. Bovengrens
# is de non-streaming-tijd: ~125 tok/s x 300s timeout ≈ 37K tokens, dus 32K blijft veilig. Een
# nóg groter bestand splitsen we apart (chunking, eigen plan); de afkap-melding hieronder zegt dat.
MAX_TOKENS = 32000
# Ruim: een vol bestand genereert richting de max (~125 tok/s -> ~256s bij 32000) plus
# adaptive-thinking-tijd. De parse draait in een losgekoppelde worker (de UI polt), dus niemand
# wacht synchroon - liever ruim dan een ReadTimeout op een groot bestand.
TIMEOUT_SECONDS = 300


class RecipeParseClient(Protocol):
    """Een client met precies een methode, zodat tests hem triviaal kunnen mocken."""

    def extract(self, content: list[dict[str, Any]]) -> dict[str, Any]:
        """Stuur de genormaliseerde content naar het model en geef de geparste JSON terug."""
        ...


class AnthropicRecipeParseClient:
    """Productie-client: een Messages-API call via raw HTTP."""

    def __init__(self, api_key: str) -> None:
        self._api_key = api_key

    def extract(self, content: list[dict[str, Any]]) -> dict[str, Any]:
        try:
            resp = requests.post(
                ANTHROPIC_URL,
                headers={
                    "content-type": "application/json",
                    "x-api-key": self._api_key,
                    "anthropic-version": "2023-06-01",
                },
                json=build_request(content),
                timeout=TIMEOUT_SECONDS,
            )
            resp.raise_for_status()
        except requests.HTTPError as exc:
            # De echte status + API-bericht tonen (niet kaal "HTTPError"), zodat een
            # mislukte parse zelf-diagnostiserend is i.p.v. een SSH-duik.
            raise ParseError(f"Claude-call mislukt: {_http_detail(exc)}") from exc
        except requests.RequestException as exc:
            raise ParseError(f"Claude-call mislukt: {type(exc).__name__}") from exc
        return extract_json(resp.json())


def _http_detail(exc: requests.HTTPError) -> str:
    """HTTP-status + de `error.message` uit de API-respons (afgekapt), of de kale type-naam."""
    resp = exc.response
    if resp is None:
        return type(exc).__name__
    try:
        message = str(resp.json().get("error", {}).get("message", ""))[:200]
    except ValueError:
        message = (resp.text or "")[:200]
    return f"HTTP {resp.status_code} {message}".strip()


def build_request(content: list[dict[str, Any]]) -> dict[str, Any]:
    """Bouw de request-body: opus-4-8, bevroren system-prompt, adaptive thinking. GEEN
    output_config - we vragen om pure JSON en parsen die zelf (zie module-docstring)."""
    return {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "system": FROZEN_PROMPT,
        "thinking": {"type": "adaptive"},
        "messages": [{"role": "user", "content": content}],
    }


def extract_json(response: dict[str, Any]) -> dict[str, Any]:
    """Pak het eerste text-block en haal de JSON eruit. Geen output_config-garantie meer,
    dus defensief: de buitenste {...} pakken (skipt markdown-fences/prose), dan json.loads."""
    for block in response.get("content", []):
        if block.get("type") == "text":
            return _json_from_text(str(block.get("text", "")))
    # Geen text-block: meestal afgekapt op max_tokens (adaptive thinking verbruikte het hele
    # budget, dus de JSON kwam er niet meer). Zeg dat eerlijk i.p.v. "onleesbaar bestand".
    if response.get("stop_reason") == "max_tokens":
        raise ParseError(
            "Het bestand was te groot om in één keer te lezen - het antwoord werd afgekapt. "
            "Splits het in kleinere delen (minder recepten per bestand) en probeer opnieuw."
        )
    raise ParseError("Geen text-block in Claude-respons.")


def _json_from_text(text: str) -> dict[str, Any]:
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ParseError("Geen JSON-object in Claude-respons.")
    try:
        parsed: dict[str, Any] = json.loads(text[start : end + 1])
    except (json.JSONDecodeError, TypeError) as exc:
        raise ParseError(f"Geen geldige JSON in Claude-respons: {type(exc).__name__}") from exc
    return parsed


def default_client() -> AnthropicRecipeParseClient:
    """Bouw de productie-client; fail-closed bij ontbrekende key (geen secrets loggen)."""
    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise ParseError("ANTHROPIC_API_KEY ontbreekt; parse-service fail-closed.")
    return AnthropicRecipeParseClient(api_key)
