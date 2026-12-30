"""Querystring van de winkelpagina's (docs/features/winkelpaginas.md): alleen via een Form."""

from __future__ import annotations

from django import forms
from django.core.validators import RegexValidator


class WinkelVariantForm(forms.Form):
    """``?gewicht=5kg``: welke zak voorgeselecteerd staat. Ongeldig = de eerste."""

    gewicht = forms.CharField(
        required=False, max_length=12, validators=[RegexValidator(r"^[0-9a-z]*$")]
    )

    def schoon(self) -> str:
        self.is_valid()
        return str(getattr(self, "cleaned_data", {}).get("gewicht") or "")


class WinkelPaginaForm(forms.Form):
    """``?pagina=2`` op een categoriepagina. Ongeldig = pagina 1."""

    pagina = forms.IntegerField(required=False, min_value=1, max_value=999)

    def schoon(self) -> int:
        self.is_valid()
        return int(getattr(self, "cleaned_data", {}).get("pagina") or 1)


class WatertemperatuurForm(forms.Form):
    """``?meel=13&ruimte=19&deeg=24&kneden=hand``: invoer van de rekenhulp (GET, zonder JavaScript).

    Grenzen ruim om wat een bakker meet; een waarde erbuiten is ongeldig en toont de lege staat.
    """

    meel = forms.DecimalField(min_value=-10, max_value=60, decimal_places=1, label="Meel")
    ruimte = forms.DecimalField(
        min_value=-10, max_value=50, decimal_places=1, required=False, label="Ruimte"
    )
    deeg = forms.DecimalField(
        min_value=15, max_value=35, decimal_places=1, required=False, label="Deeg"
    )
    kneden = forms.ChoiceField(
        choices=[("hand", "Met de hand"), ("machine", "Met een machine"), ("eigen", "Eigen")],
        required=False,
    )
    wrijving = forms.DecimalField(
        min_value=0, max_value=30, decimal_places=1, required=False, label="Wrijving"
    )
    desem = forms.DecimalField(
        min_value=-5, max_value=45, decimal_places=1, required=False, label="Desem"
    )
    aandeel = forms.DecimalField(
        min_value=0, max_value=100, decimal_places=1, required=False, label="Aandeel"
    )
