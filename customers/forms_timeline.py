"""Forms voor de klant-tijdlijn (``customers/views/timeline.py``).

Alle input van de tijdlijn gaat hierdoor (ADR-0002). Bij het filter-form vallen ongeldige
waarden stil terug op de standaard (alles, pagina 1), net als ``CustomerTabFilterForm``:
een verkeerde link toont dan gewoon de hele tijdlijn in plaats van een foutpagina. Bij het
verwijder-form juist niet: daar is een onbekende of vreemde beoordeling een harde fout,
zodat er nooit iets van een andere klant of een andere bakkerij weggaat.
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext as _

from core.forms import TenantForm
from customers.services.customer_timeline import SOORTEN
from products.models import ProductRating

# Bovengrens: elke bron haalt pagina * 50 + 1 rijen op; 200 pagina's = 10.000 rijen.
MAX_PAGINA = 200


class TimelineFilterForm(TenantForm):
    """Soort (whitelist), alleen-wat-misging en pagina (1 t/m ``MAX_PAGINA``)."""

    soort = forms.CharField(required=False, max_length=20)
    alleen_misging = forms.BooleanField(required=False)
    pagina = forms.CharField(required=False, max_length=6)

    def clean_soort(self) -> str | None:
        raw = (self.cleaned_data.get("soort") or "").strip()
        return raw if raw in SOORTEN else None

    def clean_pagina(self) -> int:
        raw = (self.cleaned_data.get("pagina") or "").strip()
        # isascii: "²".isdigit() is waar, maar int("²") faalt.
        pagina = int(raw) if raw.isascii() and raw.isdigit() else 1
        return min(max(pagina, 1), MAX_PAGINA)

    def filters(self) -> dict[str, Any]:
        """De schone filterwaarden voor ``bouw_tijdlijn``; standaard bij een ongeldige form."""
        if not self.is_valid():
            return {"soort": None, "alleen_misging": False, "pagina": 1}
        return {
            "soort": self.cleaned_data["soort"],
            "alleen_misging": self.cleaned_data["alleen_misging"],
            "pagina": self.cleaned_data["pagina"],
        }


class BeoordelingVerwijderForm(TenantForm):
    """Welke beoordeling weg mag: eentje van deze klant binnen deze bakkerij.

    De scoping loopt via ``order__tenant``, want ``ProductRating`` heeft geen tenant-veld
    en de statische scoping-guard kijkt daarom niet naar dit model.
    """

    beoordeling_id = forms.IntegerField(min_value=1)

    def __init__(self, *args: Any, customer: Any = None, **kwargs: Any) -> None:
        self.customer = customer
        super().__init__(*args, **kwargs)

    def clean_beoordeling_id(self) -> ProductRating:
        rating = (
            ProductRating.objects.filter(
                pk=self.cleaned_data["beoordeling_id"],
                customer=self.customer,
                order__tenant=self.tenant,
            )
            .select_related("product", "order")
            .first()
        )
        if rating is None:
            raise forms.ValidationError(_("Deze beoordeling bestaat niet bij deze klant."))
        return rating
