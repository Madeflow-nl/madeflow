"""Beperkt contract voor voorbereide vertalingen van eigen inhoud (COMMIT_30).

Legt vast welke tekstvelden een vertaling mogen krijgen, hoe de NL-bron canoniek
wordt gemaakt en gehasht, en wanneer een aangeleverde vertaling bruikbaar is. Dit
module schrijft niets en kent geen modelnaam- of object-ID-invoer: opslag en
import bouwen hierop in hun eigen typed modellen (docs/features/meertaligheid.md).
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Literal

from django.db.models import Model

from core.language_policy import normalize_language
from core.sanitize import sanitize_html

Markup = Literal["plain", "html"]


@dataclass(frozen=True)
class ContentField:
    """Een toegelaten tekstveld: van welk model, welke opmaak en hoe lang."""

    model: str
    field: str
    markup: Markup
    max_length: int | None = None


# Allowlist in code. Prijs, voorraad, allergenen en identiteit staan hier bewust niet in.
CONTENT_FIELDS: dict[str, dict[str, ContentField]] = {
    # Productnaam is een eigennaam en blijft letterlijk ("Pain aux céréales" blijft zo;
    # 2026-11-08 "1a"). De uitleg is vertaalbaar zodat de klant snapt wat het is.
    "product": {
        "short_description": ContentField("products.Product", "short_description", "plain", 160),
        "description": ContentField("products.Product", "description", "plain"),
    },
    "category": {"name": ContentField("products.ProductCategory", "name", "plain", 100)},
    "option": {"name": ContentField("products.ProductOption", "name", "plain", 100)},
    # Ondertekening is een persoonsnaam en blijft letterlijk; links en afbeeldingen zijn geen tekst.
    "page": {
        "title": ContentField("pages.Page", "title", "plain", 200),
        "meta_description": ContentField("pages.Page", "meta_description", "plain", 160),
        "content": ContentField("pages.Page", "content", "html"),
    },
    "page_section": {
        "heading": ContentField("pages.PageSection", "heading", "plain", 200),
        "kicker": ContentField("pages.PageSection", "kicker", "plain", 80),
        "body": ContentField("pages.PageSection", "body", "html"),
        "image_alt": ContentField("pages.PageSection", "image_alt", "plain", 200),
        "link_text": ContentField("pages.PageSection", "link_text", "plain", 60),
    },
    "page_section_item": {
        "title": ContentField("pages.PageSectionItem", "title", "plain", 200),
        "body": ContentField("pages.PageSectionItem", "body", "html"),
        "link_text": ContentField("pages.PageSectionItem", "link_text", "plain", 60),
    },
    "faq": {
        "question": ContentField("shop.FaqItem", "question", "plain", 300),
        "answer": ContentField("shop.FaqItem", "answer", "html"),
    },
    # Vaste winkelteksten van de bakkerij: voorwaarden, sluiting en bezorgen.
    "tenant": {
        "legal_terms_title": ContentField("core.Tenant", "legal_terms_title", "plain", 100),
        "legal_terms_content": ContentField("core.Tenant", "legal_terms_content", "plain"),
        "legal_privacy_title": ContentField("core.Tenant", "legal_privacy_title", "plain", 100),
        "legal_privacy_content": ContentField("core.Tenant", "legal_privacy_content", "plain"),
        "legal_cookies_title": ContentField("core.Tenant", "legal_cookies_title", "plain", 100),
        "legal_cookies_content": ContentField("core.Tenant", "legal_cookies_content", "plain"),
        "vacation_message": ContentField("core.Tenant", "vacation_message", "plain", 200),
        "delivery_area_text": ContentField("core.Tenant", "delivery_area_text", "plain", 200),
        "delivery_day_text": ContentField("core.Tenant", "delivery_day_text", "plain", 100),
    },
    # Openingstijden als vrije tekst (2026-11-08 "1a"); naam en adres blijven letterlijk.
    "pickup_location": {
        "opening_hours": ContentField("orders.PickupLocation", "opening_hours", "plain", 200),
    },
    # Winkelnaam en bakkersnaam blijven letterlijk.
    "brandkit": {
        "tagline": ContentField("branding.BrandKit", "tagline", "plain", 255),
        "hero_title": ContentField("branding.BrandKit", "hero_title", "plain", 200),
        "about_heading": ContentField("branding.BrandKit", "about_heading", "plain", 200),
        "about_text": ContentField("branding.BrandKit", "about_text", "html"),
        "about_photo_caption": ContentField(
            "branding.BrandKit", "about_photo_caption", "plain", 80
        ),
        "about_link_text": ContentField("branding.BrandKit", "about_link_text", "plain", 60),
        "tip_kop": ContentField("branding.BrandKit", "tip_kop", "plain", 60),
    },
    # Eigen verzendmails; de ondertekening is een naam.
    "verzendmails": {
        "ingepakt_onderwerp": ContentField(
            "notifications.Verzendmails", "ingepakt_onderwerp", "plain", 150
        ),
        "ingepakt_tekst": ContentField(
            "notifications.Verzendmails", "ingepakt_tekst", "plain", 2000
        ),
        "onderweg_onderwerp": ContentField(
            "notifications.Verzendmails", "onderweg_onderwerp", "plain", 150
        ),
        "onderweg_tekst": ContentField(
            "notifications.Verzendmails", "onderweg_tekst", "plain", 2000
        ),
    },
}

_PLACEHOLDER = re.compile(r"%\([A-Za-z_][A-Za-z0-9_]*\)[sd]|\{[A-Za-z_][A-Za-z0-9_]*\}")
_DIGITS = re.compile(r"\d+")
_TAG = re.compile(r"<\s*[A-Za-z/!?]")
_HASH = re.compile(r"[0-9a-f]{64}")


class ContentContractError(ValueError):
    """Vertaling past niet in het contract; `code` is stabiel voor tests en audit."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class PreparedText:
    """Aangeleverde vertaling van één veld, zoals een import hem binnenkrijgt."""

    kind: str
    field: str
    language: str
    source_hash: str
    translation_version: int
    text: str


@dataclass(frozen=True)
class ValidatedText:
    """Gecontroleerde vertaling: canonieke tekst, genormaliseerde taal, zelfde bronhash."""

    kind: str
    field: str
    language: str
    source_hash: str
    translation_version: int
    text: str


def content_field(kind: str, field: str) -> ContentField:
    """Geef het toegelaten veld of weiger met `unknown_field`."""
    spec = CONTENT_FIELDS.get(kind, {}).get(field)
    if spec is None:
        raise ContentContractError("unknown_field")
    return spec


def canonical_text(value: str, markup: Markup) -> str:
    """NFC, regeleinden als \\n, buitenste witruimte weg; HTML eerst door de sanitizer."""
    text = unicodedata.normalize("NFC", value or "").replace("\r\n", "\n").replace("\r", "\n")
    if markup == "html":
        text = sanitize_html(text)
    return text.strip()


def source_hash(kind: str, field: str, source: str) -> str:
    """SHA-256 over objectsoort, veld en canonieke brontekst; niets anders telt mee."""
    spec = content_field(kind, field)
    payload = f"{kind}.{field}\n{canonical_text(source, spec.markup)}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def object_source_hash(obj: Model, kind: str, field: str) -> str:
    """Bronhash van het actuele veld van dit object; het object moet bij de soort horen."""
    spec = content_field(kind, field)
    if obj._meta.label != spec.model:
        raise ContentContractError("wrong_object")
    return source_hash(kind, field, str(getattr(obj, spec.field) or ""))


def _tokens(text: str) -> tuple[Counter[str], Counter[str]]:
    """Placeholders en cijferreeksen; decimaalteken mag per taal verschillen."""
    placeholders = Counter(_PLACEHOLDER.findall(text))
    return placeholders, Counter(_DIGITS.findall(_PLACEHOLDER.sub(" ", text)))


def _check_markup(text: str, spec: ContentField) -> None:
    if spec.markup == "plain" and _TAG.search(text):
        raise ContentContractError("unsafe_markup")
    if spec.markup == "html" and sanitize_html(text).strip() != text:
        raise ContentContractError("unsafe_markup")


def validate_prepared_text(item: PreparedText, current_source: str) -> ValidatedText:
    """Controleer een vertaling tegen de actuele NL-bron; weigert fail-closed.

    Vrijgave van de taal telt niet: voorbereide inhoud mag vóór vrijgave klaarstaan.
    NL is de bron en nooit een vertaling.
    """
    spec = content_field(item.kind, item.field)
    language = normalize_language(item.language)
    if language is None or language == "nl":
        raise ContentContractError("unsupported_language")
    version = item.translation_version
    if type(version) is not int or version < 1:
        raise ContentContractError("invalid_version")
    if not _HASH.fullmatch(item.source_hash or "") or item.source_hash != source_hash(
        item.kind, item.field, current_source
    ):
        raise ContentContractError("stale_source")
    text = unicodedata.normalize("NFC", item.text or "").replace("\r\n", "\n").strip()
    if not text:
        raise ContentContractError("empty_text")
    if spec.max_length is not None and len(text) > spec.max_length:
        raise ContentContractError("too_long")
    _check_markup(text, spec)
    source_placeholders, source_numbers = _tokens(canonical_text(current_source, spec.markup))
    placeholders, numbers = _tokens(text)
    if placeholders != source_placeholders:
        raise ContentContractError("placeholder_mismatch")
    if numbers != source_numbers:
        raise ContentContractError("number_mismatch")
    return ValidatedText(
        kind=item.kind,
        field=item.field,
        language=language,
        source_hash=item.source_hash,
        translation_version=version,
        text=text,
    )
