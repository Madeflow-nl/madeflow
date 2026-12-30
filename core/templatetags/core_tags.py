"""General-purpose template filters for the core app."""

from __future__ import annotations

import json
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from django import template
from django.template.defaultfilters import date as datumfilter
from django.templatetags.static import static
from django.utils.translation import get_language

from core.allergen_labels import allergeen_label, allergeen_labels
from core.language_assets import LANGUAGE_ASSET_PATHS
from core.language_dates import taalformaat
from core.language_policy import LANGUAGE_CHOICES, allowed_languages, normalize_language
from core.role_labels import role_label

register = template.Library()


@register.filter(name="allergeen_label")
def allergeen_label_filter(code: str) -> str:
    """Naam van een EU-allergeen in de taal van het scherm (``{{ code|allergeen_label }}``)."""
    return allergeen_label(code)


@register.filter(name="allergeen_namen")
def allergeen_namen_filter(codes: list[str] | None) -> str:
    """Namen van EU-allergenen in de taal van het scherm, met komma's (``{{ codes|allergeen_namen }}``)."""
    return ", ".join(allergeen_labels(codes or []))


@register.filter(name="rol_label")
def rol_label(role: str) -> str:
    """Rolnaam van een medewerker in de actieve taal (zie ``core.role_labels``)."""
    return role_label(role)


@register.simple_tag(takes_context=True)
def language_choices(context: template.Context) -> tuple[tuple[str, str, str], ...]:
    """Vrijgegeven talen (code, naam, vlag-URL) van de request-tenant; NL-only toont geen keuze.

    De vlag is alleen herkenning naast de taalnaam, nooit de enige aanwijzing; EN = Brits.
    """
    allowed = allowed_languages(getattr(context.get("request"), "tenant", None))
    return tuple(
        (code, name, static(f"img/flags/{code}.svg"))
        for code, name in LANGUAGE_CHOICES
        if code in allowed
    )


@register.simple_tag(takes_context=True)
def language_catalog_url(context: template.Context) -> str:
    """Statische JS-catalogus van de requesttaal; onbekend valt terug op NL."""
    code = normalize_language(getattr(context.get("request"), "LANGUAGE_CODE", None))
    return static(LANGUAGE_ASSET_PATHS[code or "nl"])


_OG_LOCALES = {"nl": "nl_NL", "en": "en_GB", "de": "de_DE", "fr": "fr_FR"}


@register.simple_tag(takes_context=True)
def language_og_locale(context: template.Context) -> str:
    """og:locale van de requesttaal; onbekend valt terug op nl_NL."""
    code = normalize_language(getattr(context.get("request"), "LANGUAGE_CODE", None))
    return _OG_LOCALES[code or "nl"]


# Zelfde tabel als Django's ``json_script``: JSON blijft geldig, maar kan een
# ``<script>``-blok niet meer sluiten of een entiteit vormen.
_JSON_SCRIPT_ESCAPES = {ord("<"): "\\u003C", ord(">"): "\\u003E", ord("&"): "\\u0026"}


@register.filter
def to_json(value: Any) -> str:
    """Serialize a Python object to a JSON string.

    Unlike ``|escapejs``, this produces valid JSON (double-quoted keys,
    lowercase ``true``/``false``).  Django auto-escaping converts ``"``
    to ``&quot;`` in HTML attributes; the browser decodes them back, so
    ``JSON.parse(element.dataset.foo)`` works correctly.

    ``<``, ``>`` en ``&`` worden als JSON-unicode-escapes geschreven, zodat de
    uitvoer ook met ``|safe`` binnen een ``<script>`` niet kan uitbreken
    (BakteamROOD okt 2026, BTR-2026-0101). Bewust geen ``mark_safe``: in een
    HTML-attribuut moet autoescape de ``"`` nog afvangen.
    """
    return json.dumps(value).translate(_JSON_SCRIPT_ESCAPES)


# Bedragnotatie per taal (COMMIT_46C002), alleen voor weergave. NL met duizendpunt: "€ 1.128,55"
# (besluit eigenaar 3 dec 2026, NL-13a; geldt ook in de webshop). EN/DE/FR zoals in
# static/js/webshop/bedrag.js. Mails (`mail_bedrag`) en factuur-PDF (`pdf_bedrag`) hebben een eigen
# NL-vorm en volgen dit niet.
_BEDRAG_VORM: dict[str, tuple[str, str, str, str]] = {
    # taal: (duizendtal, komma, voor, na)
    "nl": (".", ",", "€ ", ""),
    "en": (",", ".", "€", ""),
    "de": (".", ",", "", " €"),
    "fr": (" ", ",", "", " €"),
}


@register.filter
def bedrag(value: Any) -> str:
    """Bedrag met euroteken in de actieve taal; leeg bij een ongeldige waarde."""
    try:
        getal = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return ""
    duizend, komma, voor, na = _BEDRAG_VORM.get((get_language() or "nl")[:2], _BEDRAG_VORM["nl"])
    heel, cent = f"{abs(getal):.2f}".split(".")
    if duizend:
        heel = f"{int(heel):,}".replace(",", duizend)
    teken = "-" if getal < 0 else ""
    return f"{teken}{voor}{heel}{komma}{cent}{na}"


@register.filter
def taaldatum(value: Any, formaat: str) -> str:
    """Als `|date`, maar in de notatie van de actieve taal: DE "Donnerstag, 7. Mai" (76T018)."""
    return str(datumfilter(value, taalformaat(formaat)))


@register.filter
def bedrag_heel(value: Any) -> str:
    """Als `bedrag`, maar met harde spaties: het bedrag breekt midden in een zin niet af.

    Voor een bedrag dat als placeholder in een lopende zin staat (61T016); NL houdt zo de
    oude `&euro;&nbsp;`-vorm. Losse bedragen in een eigen cel houden `bedrag`.
    """
    return bedrag(value).replace(" ", "\u00a0")


@register.filter
def strong_delen(zin: str) -> tuple[str, str, str]:
    """Splits een vertaalde zin rond zijn ene ``<strong>``: (voor, binnen, na), gewone tekst.

    Het vette deel vult de browser (Alpine ``x-text``); zonder heel ``<strong>``-deel gaat de
    hele zin naar "binnen", zodat het bedrag nooit wegvalt. De template escapet de delen.
    """
    voor, open_, rest = str(zin).partition("<strong>")
    binnen, sluit, na = rest.partition("</strong>")
    if not open_ or not sluit:
        return "", str(zin), ""
    return voor, binnen, na


@register.filter
def upcoming_extra_days(location: Any, today: date) -> list[dict[str, Any]]:
    """Komende extra open dagen van een afhaallocatie, vanaf ``today``.

    Dunne brug naar ``PickupLocation.upcoming_extra_days`` (een template kan geen
    argument aan een methode meegeven). Zie docs/features/extra-openingsdag.md.
    """
    rows: list[dict[str, Any]] = location.upcoming_extra_days(today)
    return rows
