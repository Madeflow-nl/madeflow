"""Buitendeur voor het openbare leveranciersprofiel (docs/features/winkelpaginas.md)."""

from __future__ import annotations

from typing import Any

from django import forms
from django.forms import inlineformset_factory
from django.utils.translation import gettext_lazy, pgettext_lazy

from sourcing.models import Supplier
from sourcing.models_profiel import LeverancierFeit


class LeveranciersprofielForm(forms.ModelForm):  # type: ignore[type-arg]
    """Naam voor klanten, plaats, tekst, bron, foto met maker en of het profiel openbaar is."""

    class Meta:
        model = Supplier
        fields = [
            "openbare_naam",
            "plaats",
            "korte_tekst",
            "bron_url",
            "foto",
            "foto_maker",
            "openbaar",
        ]
        labels = {
            "openbare_naam": gettext_lazy("Naam voor klanten"),
            "plaats": gettext_lazy("Plaats"),
            "korte_tekst": gettext_lazy("Wie ze zijn"),
            "bron_url": gettext_lazy("Website of bron"),
            "foto": gettext_lazy("Foto"),
            "foto_maker": gettext_lazy("Foto gemaakt door"),
            "openbaar": gettext_lazy("Toon dit profiel op de productpagina's"),
        }
        widgets = {"korte_tekst": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        for naam, veld in self.fields.items():
            if naam == "openbaar":
                continue
            klasse = "form-textarea" if naam == "korte_tekst" else "form-input"
            veld.widget.attrs.setdefault("class", klasse)


FEIT_LABELS: dict[str, Any] = {
    "sleutel": pgettext_lazy("leveranciersfeit", "Wat"),
    "waarde": gettext_lazy("Waarde"),
    "bron_url": gettext_lazy("Bron"),
    "volgorde": gettext_lazy("Volgorde"),
}
FeitenFormSet: Any = inlineformset_factory(
    Supplier,
    LeverancierFeit,
    fields=["sleutel", "waarde", "bron_url", "volgorde"],
    labels=FEIT_LABELS,
    widgets={
        "sleutel": forms.TextInput(
            attrs={"class": "form-input", "placeholder": gettext_lazy("Biologisch sinds")}
        ),
        "waarde": forms.TextInput(attrs={"class": "form-input", "placeholder": "2002"}),
        "bron_url": forms.URLInput(attrs={"class": "form-input", "placeholder": "https://"}),
        "volgorde": forms.NumberInput(attrs={"class": "form-input", "min": "0"}),
    },
    extra=2,
    can_delete=True,
    max_num=30,
    validate_max=True,
)
