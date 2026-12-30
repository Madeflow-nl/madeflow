"""Webhookmeldingen van Exact Online: handtekening controleren (COMMIT_16a, luisterpost).

Exact stuurt ``{"Content": {...}, "HashCode": "..."}``. ``HashCode`` is HMAC-SHA256 over de
``Content``-node zoals hij in de body staat, met het webhook-geheim van de app. Daarom wordt
de ruwe tekst van die node gehasht, niet een opnieuw opgebouwde JSON. Bij het abonneren POST
Exact eerst naar het adres en verwacht 200; zo'n aanmelding heeft geen ``Content``.

Een melding is een aanleiding, geen bron van waarheid: wat er echt betaald is leest MadeFlow
zelf bij Exact (``exact_paid``). Deze luisterpost doet nog niets met de melding behalve
vastleggen dat hij kwam (spike-toets B: geeft afletteren een melding?).
"""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

EXACT_WEBHOOK_PATH = "/webhooks/exact/"
MAX_BODY_BYTES = 65_536
_CONTENT_KEY = '"Content"'


def raw_content(body: str) -> str:
    """De ruwe tekst van de ``Content``-node, of '' als hij er niet (heel) in staat."""
    start = body.find(_CONTENT_KEY)
    if start < 0:
        return ""
    brace = body.find("{", start + len(_CONTENT_KEY))
    if brace < 0 or body[start + len(_CONTENT_KEY) : brace].strip() != ":":
        return ""
    depth, in_string, escaped = 0, False, False
    for index in range(brace, len(body)):
        char = body[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return body[brace : index + 1]
    return ""


def verify(body: str, hash_code: str, secret: str) -> bool:
    """Klopt de handtekening? Zonder geheim of zonder Content nooit."""
    content = raw_content(body)
    if not secret or not content or not hash_code:
        return False
    expected = hmac.new(secret.encode(), content.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.upper(), hash_code.strip().upper())


def summary(content: dict[str, Any]) -> dict[str, str]:
    """Wat er van een melding gelogd mag worden: soort, actie en administratie, geen inhoud."""
    return {
        "topic": str(content.get("Topic") or "")[:40],
        "action": str(content.get("Action") or "")[:20],
        "division": str(content.get("Division") or "")[:20],
    }


def parse(body: str) -> tuple[dict[str, Any], str]:
    """``(Content, HashCode)`` uit de body; leeg als het geen melding is (aanmelding)."""
    try:
        payload = json.loads(body) if body.strip() else {}
    except ValueError:
        return {}, ""
    if not isinstance(payload, dict) or not isinstance(payload.get("Content"), dict):
        return {}, ""
    return payload["Content"], str(payload.get("HashCode") or "")
