"""Zijbalk-menu voor de backoffice (zie ``core.navigatie``)."""

from __future__ import annotations

from typing import Any

from django import template

from core.navigatie import ZichtbaarItem, subnav_voor, zijbalk_voor

register = template.Library()


def _item(item: ZichtbaarItem, context: template.Context) -> dict[str, Any]:
    return {
        "label": item.label,
        "href": item.href,
        "actief": item.actief,
        "extern": item.extern,
        "badge": int(context.get(item.badge) or 0) if item.badge else 0,
    }


@register.simple_tag(takes_context=True)
def zijbalk_menu(context: template.Context) -> dict[str, Any]:
    """Knop, groepen en voet voor het rolniveau van de ingelogde gebruiker, met badgewaarden."""
    request = context.get("request")
    match = getattr(request, "resolver_match", None)
    zijbalk = zijbalk_voor(int(context.get("staff_level") or 0), match, context.get("tenant"))
    return {
        "knop": _item(zijbalk.knop, context) if zijbalk.knop else None,
        "groepen": [
            {"label": groep.label, "items": [_item(i, context) for i in groep.items]}
            for groep in zijbalk.groepen
        ],
        "voet": [_item(i, context) for i in zijbalk.voet],
    }


@register.inclusion_tag("components/subnav_tabs.html", takes_context=True)
def subnav(context: template.Context, onderdeel: str) -> dict[str, Any]:
    """Tabbalk met de subpagina's van een onderdeel (``core.navigatie.SUBNAV``)."""
    request = context.get("request")
    match = getattr(request, "resolver_match", None)
    tabs = subnav_voor(
        onderdeel, int(context.get("staff_level") or 0), match, context.get("tenant")
    )
    return {
        "tabs": [
            {
                "label": tab.label,
                "href": tab.href,
                "actief": tab.actief,
                "badge": int(context.get(tab.badge) or 0) if tab.badge else 0,
            }
            for tab in tabs
        ]
    }
