"""Redis-URL met wachtwoord (hardening na de koude audit, punt 9; 12 dec 2026)."""

from __future__ import annotations

from urllib.parse import quote, urlsplit, urlunsplit


def redis_url_met_wachtwoord(url: str, wachtwoord: str) -> str:
    """Zet het wachtwoord in de URL, tenzij die leeg is of al een inlog draagt."""
    if not wachtwoord:
        return url
    delen = urlsplit(url)
    if "@" in delen.netloc:
        return url
    return urlunsplit(delen._replace(netloc=f":{quote(wachtwoord, safe='')}@{delen.netloc}"))
