"""Querystring van de deuren (docs/features/twee-deuren.md): alleen via een Form, nooit rauw."""

from __future__ import annotations

from django import forms
from django.core.validators import RegexValidator


class DeurQueryForm(forms.Form):
    # Actiecode die via een (oude) link meekomt; alleen letters, cijfers, - en _.
    code = forms.CharField(
        required=False,
        max_length=40,
        validators=[RegexValidator(r"^[A-Za-z0-9_-]*$")],
    )
    # ?kies=1: de deuren opnieuw tonen.
    kies = forms.BooleanField(required=False)
    # ?brood=1: net door de deur Brood gekomen; dan dag en afhaalpunt, geen deuren.
    brood = forms.BooleanField(required=False)
    # Een een oude link van een verhuisde winkel wijst via de postdeur naar dit product of deze categorie.
    product = forms.IntegerField(required=False, min_value=1)
    # Vanaf een winkelpagina: de gekozen zak (variant) van dat product.
    variant = forms.IntegerField(required=False, min_value=1)
    categorie = forms.SlugField(required=False, max_length=100)

    def schoon(self) -> dict[str, object]:
        """Geldige waarden per veld; een ongeldig veld valt weg, de rest blijft staan."""
        self.is_valid()
        data = getattr(self, "cleaned_data", {})
        return {
            "code": data.get("code") or "",
            "kies": bool(data.get("kies")),
            "brood": bool(data.get("brood")),
            "product": data.get("product"),
            "variant": data.get("variant"),
            "categorie": data.get("categorie") or "",
        }
