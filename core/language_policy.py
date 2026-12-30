"""Canonieke taalcodes; ondersteuning geeft nog geen recht om een taal te kiezen.

Geen request-, database- of globale vertaalstaat. Callers leveren hun eigen tenant
en gevalideerde identiteit; historische taal is onafhankelijk van nieuwe vrijgave.
ValueError-codes zijn intern. Formulieren leveren later hun vertaalde veldmelding.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.models import Tenant

SUPPORTED_LANGUAGES = ("nl", "en", "de", "fr")
LANGUAGE_PACK_NL = "nl"
LANGUAGE_PACK_ALL = "nl_en_de_fr"
LANGUAGE_CHOICES = (
    ("nl", "Nederlands"),
    ("en", "English"),
    ("de", "Deutsch"),
    ("fr", "Français"),
)


def normalize_language(value: object) -> str | None:
    """Lees canonieke codes en de bestaande NL-alias; onbekend is geen voorkeur."""
    if not isinstance(value, str):
        return None
    code = value.strip().lower().replace("_", "-")
    if code == "nl-nl":
        code = "nl"
    return code if code in SUPPORTED_LANGUAGES else None


def require_supported_language(value: object) -> str:
    """Valideer opgeslagen documenttaal of voorbereide inhoud, los van vrijgave."""
    code = normalize_language(value)
    if code is None:
        raise ValueError("unsupported_language")
    return code


def allowed_languages(tenant: Tenant | None) -> tuple[str, ...]:
    """Alleen het volledige vrijgegeven pakket opent EN/DE/FR; onbekend blijft NL."""
    if tenant is not None and tenant.language_pack == LANGUAGE_PACK_ALL:
        return SUPPORTED_LANGUAGES
    return ("nl",)


def require_selectable_language(tenant: Tenant | None, value: object) -> str:
    """Schrijven van een nieuwe keuze vereist een ondersteunde én vrijgegeven taal."""
    code = require_supported_language(value)
    if code not in allowed_languages(tenant):
        raise ValueError("language_not_released")
    return code


def resolve_interactive_language(tenant: Tenant | None, *candidates: object) -> str:
    """Eerste vrijgegeven leestaal, dan tenantstandaard/NL; schrijven is strikter."""
    allowed = allowed_languages(tenant)
    default = tenant.default_language if tenant is not None else None
    for candidate in (*candidates, default):
        code = normalize_language(candidate)
        if code in allowed:
            return code
    return "nl"
