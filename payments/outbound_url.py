"""Fail-closed policy voor server-side requests naar publieke HTTPS-doelen.

De policy doet zelf geen HTTP-call. Zij valideert URL-vorm, resolveert alle
adressen en geeft die IP-set terug aan de transportlaag. Redirects worden per
hop opnieuw opgebouwd en door dezelfde validatie gestuurd.
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

MAX_REDIRECTS = 3
_HTTPS_PORT = 443


class OutboundUrlError(ValueError):
    """Een outbound doel is niet aantoonbaar een publiek HTTPS-doel."""


@dataclass(frozen=True, slots=True)
class ValidatedOutboundUrl:
    """URL plus alle IP-adressen die tijdens de policycheck publiek waren."""

    url: str
    ip_addresses: tuple[str, ...]


def _safe_url_parts(url: str) -> tuple[str, str, int]:
    """Parse een strikte HTTPS-URL en geef URL, host en effectieve poort terug."""
    candidate = url.strip()
    if not candidate or any(
        character.isspace() or ord(character) < 32 or ord(character) == 127
        for character in candidate
    ):
        raise OutboundUrlError("De doel-URL is ongeldig.")

    try:
        parsed = urlsplit(candidate)
        port = parsed.port
    except ValueError:
        raise OutboundUrlError("De doel-URL is ongeldig.") from None

    if parsed.scheme.lower() != "https":
        raise OutboundUrlError("Alleen HTTPS-doelen zijn toegestaan.")
    if parsed.username is not None or parsed.password is not None:
        raise OutboundUrlError("Credentials in een doel-URL zijn niet toegestaan.")

    host = parsed.hostname
    if not host:
        raise OutboundUrlError("De doel-URL mist een geldige host.")
    normalized_host = host.rstrip(".").lower()
    if (
        not normalized_host
        or normalized_host == "localhost"
        or normalized_host.endswith(".localhost")
    ):
        raise OutboundUrlError("Een lokaal doel is niet toegestaan.")
    if port == 0 or parsed.netloc.endswith(":"):
        raise OutboundUrlError("De doel-URL bevat een ongeldige poort.")
    return candidate, host, port or _HTTPS_PORT


def _parse_ip(raw_address: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Parse een resolveradres en verwijder alleen een eventuele IPv6-scope."""
    try:
        return ipaddress.ip_address(raw_address.split("%", 1)[0])
    except ValueError:
        raise OutboundUrlError("DNS gaf een ongeldig adres terug.") from None


def _is_public_ip(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Sta alleen globaal routeerbare unicast-adressen toe."""
    return bool(
        address.is_global
        and not address.is_private
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_multicast
        and not address.is_reserved
        and not address.is_unspecified
    )


def _resolve_public_addresses(host: str, port: int) -> tuple[str, ...]:
    """Resolveer alle adressen en weiger de hele set zodra er twijfel is."""
    if "%" in host:
        raise OutboundUrlError("IPv6-scope-ID's zijn niet toegestaan.")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None

    if literal is not None:
        if not _is_public_ip(literal):
            raise OutboundUrlError("Het doeladres is niet publiek.")
        return (str(literal),)

    try:
        answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise OutboundUrlError("De doelhost kan niet veilig worden opgelost.") from None
    if not answers:
        raise OutboundUrlError("De doelhost gaf geen adressen terug.")

    addresses: set[str] = set()
    for answer in answers:
        try:
            family = answer[0]
            address = _parse_ip(str(answer[4][0]))
        except (IndexError, TypeError):
            raise OutboundUrlError("DNS gaf een ongeldig antwoord terug.") from None
        if family not in (socket.AF_INET, socket.AF_INET6):
            raise OutboundUrlError("DNS gaf een niet-ondersteund adrestype terug.")
        if not _is_public_ip(address):
            raise OutboundUrlError("De doelhost verwijst naar een niet-publiek adres.")
        addresses.add(str(address))
    if not addresses:
        raise OutboundUrlError("De doelhost gaf geen adressen terug.")
    return tuple(sorted(addresses))


def validate_outbound_url(url: str) -> ValidatedOutboundUrl:
    """Valideer een publiek HTTPS-doel zonder een HTTP-call uit te voeren."""
    candidate, host, port = _safe_url_parts(url)
    addresses = _resolve_public_addresses(host, port)
    return ValidatedOutboundUrl(url=candidate, ip_addresses=addresses)


def validate_redirect_target(
    current_url: str,
    location: str | None,
    *,
    redirects_followed: int,
) -> ValidatedOutboundUrl:
    """Valideer het volgende redirectdoel en blokkeer meer dan drie hops."""
    if redirects_followed < 0 or redirects_followed >= MAX_REDIRECTS:
        raise OutboundUrlError("De redirectlimiet is bereikt.")
    if location is None or not location.strip():
        raise OutboundUrlError("De redirect mist een geldig doel.")
    return validate_outbound_url(urljoin(current_url, location.strip()))
