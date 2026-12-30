"""Testhelper: OAuth-callback plus de afrondstap op de tenant-host.

Sinds BakteamROOD okt 2026 (B1) parkeert de callback de code en stuurt hij door
naar ``/oauth/finish/...`` op de tenant-host. Tests die de hele koppeling willen
doorlopen, volgen die doorverwijzing met de ingelogde client.
"""

from __future__ import annotations

from typing import Any, cast
from urllib.parse import parse_qsl, urlsplit

from django.http import HttpResponse
from django.test import Client


def oauth_callback_and_finish(
    client: Client,
    path: str,
    data: dict[str, str],
    *,
    finish_client: Client | None = None,
    **extra: Any,
) -> HttpResponse:
    """GET de callback en, als die doorstuurt naar de afrondstap, volg die ook.

    ``finish_client`` is de (ingelogde) client op de tenant-host; default dezelfde
    client. Stuurt de callback niet door naar een afrondstap (bijv. 400), dan komt
    dat antwoord ongewijzigd terug.
    """
    resp = cast(HttpResponse, client.get(path, data, **extra))
    location = resp.get("Location", "") if resp.status_code == 302 else ""
    if "/oauth/finish/" not in location:
        return resp
    parts = urlsplit(location)
    finisher = finish_client or client
    return cast(HttpResponse, finisher.get(parts.path, dict(parse_qsl(parts.query))))
