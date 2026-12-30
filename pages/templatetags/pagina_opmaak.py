"""Kleine opmaakhulpjes voor de blokken van het website-thema."""

from __future__ import annotations

import html

from django import template
from django.utils.html import format_html, strip_tags
from django.utils.safestring import SafeString

register = template.Library()


@register.filter
def kop_met_accent(kop: str) -> SafeString:
    """Een kop van twee zinnen met de tweede zin cursief: "Goede spullen. <em>Daar begint het mee.</em>".

    Eén zin blijft gewoon staan. Alles wordt ge-escaped; alleen de <em> is van ons.
    """
    tekst = str(kop or "").strip()
    eerste, punt, rest = tekst.partition(". ")
    if not punt or not rest.strip():
        return format_html("{}", tekst)
    return format_html("{}. <em>{}</em>", eerste, rest.strip())


@register.filter
def voornaam(naam: str) -> str:
    """Het eerste woord van een naam: "Jan de Vries" wordt "Jan"."""
    delen = str(naam or "").split()
    return delen[0] if delen else ""


@register.filter
def citaat(tekst: str) -> str:
    """De tekst van een blok als kaal citaat: zonder HTML en zonder witruimte eromheen."""
    # De body is opgeslagen als HTML met entities; zonder unescape escapet de template ze
    # nog een keer en staat er "zo&#x27;n" op de site.
    return html.unescape(strip_tags(str(tekst or ""))).strip()


@register.filter
def blok_soort(section_type: str) -> str:
    """Naam van een bloksoort in de actieve taal (zie ``pages.section_labels``)."""
    from pages.section_labels import section_type_label

    return section_type_label(section_type)
