"""SSRF-bestendig HTTPS-transport voor BTCPay Greenfield-calls."""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from typing import Any, cast
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from requests.models import PreparedRequest
from urllib3.connectionpool import ConnectionPool

from payments.outbound_url import (
    OutboundUrlError,
    ValidatedOutboundUrl,
    validate_outbound_url,
    validate_redirect_target,
)

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_STORE_ID_PATTERN = re.compile(r"[A-Za-z0-9]{1,100}\Z")


def validate_btcpay_store_id(store_id: str) -> str:
    """Sta alleen een begrensde alfanumerieke Greenfield-padcomponent toe."""
    if not _STORE_ID_PATTERN.fullmatch(store_id):
        raise ValueError("De BTCPay-store-ID is ongeldig.")
    return store_id


class _PinnedHttpsAdapter(HTTPAdapter):
    """Verbind met het gevalideerde IP en behoud hostnaam voor TLS-validatie."""

    def __init__(self, ip_address: str, tls_hostname: str, port: int) -> None:
        self.ip_address = ip_address
        self.tls_hostname = tls_hostname
        self.port = port
        super().__init__(max_retries=0)

    def get_connection_with_tls_context(
        self,
        request: PreparedRequest,
        verify: bool | str | None,
        proxies: Mapping[str, str] | None = None,
        cert: str | tuple[str, str] | None = None,
    ) -> ConnectionPool:
        """Maak een pool voor het gepinde IP met de originele TLS-hostnaam."""
        if proxies:
            raise OutboundUrlError("Een proxy is niet toegestaan voor BTCPay-verkeer.")
        try:
            pool_verify = True if verify is None else verify
            _, typed_pool_kwargs = self.build_connection_pool_key_attributes(
                request, pool_verify, cert
            )
        except ValueError:
            raise OutboundUrlError("De TLS-configuratie is ongeldig.") from None
        pool_kwargs: dict[str, Any] = dict(typed_pool_kwargs)
        pool_kwargs["assert_hostname"] = self.tls_hostname
        pool_kwargs["server_hostname"] = self.tls_hostname
        return cast(
            ConnectionPool,
            self.poolmanager.connection_from_host(
                self.ip_address,
                self.port,
                "https",
                pool_kwargs=pool_kwargs,
            ),
        )


def _preferred_ip(ip_addresses: tuple[str, ...]) -> str:
    """Kies deterministisch één gevalideerd adres, bij voorkeur IPv4."""
    return min(
        ip_addresses,
        key=lambda address: (ipaddress.ip_address(address).version, address),
    )


def _authority_header(hostname: str, port: int) -> str:
    """Bouw de oorspronkelijke HTTP Host-header, inclusief afwijkende poort."""
    host = f"[{hostname}]" if ":" in hostname else hostname
    return host if port == 443 else f"{host}:{port}"


def _send_once(
    method: str,
    target: ValidatedOutboundUrl,
    *,
    json: Any = None,
    timeout: int,
    headers: Mapping[str, str] | None = None,
    stream: bool = False,
) -> requests.Response:
    """Stuur precies één request naar één vooraf gevalideerd en gepind IP."""
    parsed = urlsplit(target.url)
    hostname = parsed.hostname
    if hostname is None:
        raise OutboundUrlError("De doel-URL mist een geldige host.")
    port = parsed.port or 443
    request_headers = dict(headers or {})
    request_headers["Host"] = _authority_header(hostname, port)

    session = requests.Session()
    session.trust_env = False
    session.mount(
        "https://",
        _PinnedHttpsAdapter(_preferred_ip(target.ip_addresses), hostname, port),
    )
    try:
        return session.request(
            method,
            target.url,
            json=json,
            timeout=timeout,
            headers=request_headers,
            allow_redirects=False,
            proxies={},
            stream=stream,
        )
    finally:
        session.close()


def _origin(url: str) -> tuple[str, str, int]:
    parsed = urlsplit(url)
    hostname = parsed.hostname
    if hostname is None:
        raise OutboundUrlError("De doel-URL mist een geldige host.")
    return parsed.scheme.lower(), hostname.rstrip(".").lower(), parsed.port or 443


def request(
    method: str,
    url: str,
    *,
    json: Any = None,
    timeout: int,
    headers: Mapping[str, str] | None = None,
    stream: bool = False,
) -> requests.Response:
    """Doe een gepinde BTCPay-call met begrensde, gevalideerde redirects."""
    normalized_method = method.upper()
    target = validate_outbound_url(url)
    redirects_followed = 0

    while True:
        response = _send_once(
            normalized_method,
            target,
            json=json,
            timeout=timeout,
            headers=headers,
            stream=stream,
        )
        if response.status_code not in _REDIRECT_STATUSES:
            return response

        try:
            next_target = validate_redirect_target(
                target.url,
                response.headers.get("Location"),
                redirects_followed=redirects_followed,
            )
            if _origin(next_target.url) != _origin(target.url):
                raise OutboundUrlError("Een redirect naar een andere origin is niet toegestaan.")
            if response.status_code in {301, 302, 303} and normalized_method not in {
                "GET",
                "HEAD",
            }:
                raise OutboundUrlError("Deze redirect mag het request niet herhalen.")
        finally:
            response.close()

        target = next_target
        redirects_followed += 1
