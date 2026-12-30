"""Custom form fields voor MadeFlow.

SanitizedTextField  — strip HTML automatisch via sanitize_html()
SanitizedHTMLField  — behoud veilige HTML, strip gevaarlijke tags/attrs
DutchDecimalField   — parsed Nederlandse komma-notatie (bijv. "12,50" -> Decimal("12.50"))
"""

from __future__ import annotations

from decimal import Decimal

from django import forms

from core.sanitize import sanitize_html


class SanitizedTextField(forms.CharField):
    """CharField die alle HTML tags stript. Veilig voor plaintext velden."""

    def clean(self, value: str | None) -> str:
        value = super().clean(value)
        if value:
            # Strip alle HTML — sanitize_html behoudt safe tags, maar voor
            # plaintext velden willen we alles weg.
            from django.utils.html import strip_tags

            value = strip_tags(value).strip()
        return value


class SanitizedHTMLField(forms.CharField):
    """CharField die HTML sanitiseert via sanitize_html().

    Behoudt veilige tags (p, br, strong, em, a, etc.) maar stript
    gevaarlijke content (script, onerror, onclick, javascript:, etc.).
    Gebruik dit voor rich-text velden zoals legal content, about text, FAQ answers.
    """

    widget = forms.Textarea

    def clean(self, value: str | None) -> str:
        value = super().clean(value)
        if value:
            value = sanitize_html(value)
        return value


class DutchDecimalField(forms.DecimalField):
    """DecimalField die Nederlandse komma-notatie accepteert.

    "12,50" -> Decimal("12.50")
    "1.250,00" -> Decimal("1250.00")
    """

    def clean(self, value: str | None) -> Decimal | None:
        if isinstance(value, str):
            # Verwijder duizendtal-punten, vervang komma door punt
            value = value.strip()
            if "," in value:
                value = value.replace(".", "").replace(",", ".")
        result: Decimal | None = super().clean(value)
        return result
