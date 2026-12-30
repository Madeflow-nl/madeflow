"""Filters voor websiteontwerpen (docs/features/website-stekkerdoos.md).

Een ontwerp is een map zonder Python; wat het aan opmaak van tekst nodig heeft, staat hier.
Alles blijft gewone tekst: de filters geven delen terug, het sjabloon escapet ze.
"""

from __future__ import annotations

from django import template

from shop.services.atelier import Deel, accent_delen, woorden

register = template.Library()


@register.filter
def accent(tekst: str) -> list[Deel]:
    """``"Bestel *vooruit*"``: delen, met ``accent`` op het woord tussen sterretjes."""
    return accent_delen(str(tekst or ""))


@register.filter
def woordgroepen(tekst: str) -> list[list[Deel]]:
    """De tekst per woord (met leesteken eraan vast), voor oplichten woord voor woord."""
    return woorden(str(tekst or ""))


@register.filter
def sterren(aantal: int) -> str:
    """``4`` wordt ``★★★★☆``."""
    n = max(0, min(5, int(aantal or 0)))
    return "★" * n + "☆" * (5 - n)
