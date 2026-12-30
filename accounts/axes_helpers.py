"""Callables voor django-axes: username + client IP achter Cloudflare/Caddy."""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest


def get_username(request: HttpRequest, credentials: dict[str, Any] | None = None) -> str | None:
    """Lees de username uit credentials (auth signal) of POST, genormaliseerd.

    Zonder dit slaat axes username=None op, omdat authenticate() de credentials
    onder de key 'username' doorgeeft terwijl het shop-form 'email' gebruikt.

    De lockout-check (`axes_dispatch`, zonder credentials) en de telling
    (`user_login_failed`, met credentials) moeten dezelfde sleutel opleveren,
    anders omzeilt een aanvaller de lockout (AUTH-01). Daarom: in POST wint
    'username' altijd van 'email' (een extra 'email'-veld op de staff-login
    verandert de sleutel niet), en de waarde wordt gestript en lowercase gemaakt
    (forms strippen voor authenticate(), de voornaam-login matcht iexact).
    """
    value: Any = None
    if credentials:
        value = credentials.get("username") or credentials.get("email")
    if not value:
        value = request.POST.get("username") or request.POST.get("email")
    normalized = str(value).strip().lower() if value else ""
    return normalized or None


def get_client_ip(request: HttpRequest) -> str:
    """Lees het echte client-IP achter Cloudflare Tunnel + cloudflared + Caddy.

    Zonder dit ziet axes alleen het Docker-bridge IP van Caddy, waardoor alle
    bezoekers op één IP gegroepeerd worden en 5 failures van wie-dan-ook de
    hele site blokkeren.

    Fail-closed (B5, #3): we vertrouwen alléén `CF-Connecting-IP`. De origin is
    Cloudflare-only (firewall #10), dus die header is er altijd. `X-Forwarded-For`
    is door de client te zetten en wordt daarom NIET gebruikt; ontbreekt de
    CF-header, dan valt het terug op `REMOTE_ADDR` (niet-spoofbaar) zodat een
    aanvaller de axes-sleutel niet kan roteren.
    """
    cf_ip = request.META.get("HTTP_CF_CONNECTING_IP")
    if cf_ip:
        return str(cf_ip).strip()
    return str(request.META.get("REMOTE_ADDR", ""))
