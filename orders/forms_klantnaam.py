"""Buitendeur voor de klantnaam op een bestelling (docs/features/bestelling-klantnaam.md)."""

from __future__ import annotations

from django import forms
from django.utils.translation import gettext_lazy as _

from core.forms import TenantForm
from orders.services.bestelling_klantnaam import MAX_NAAM_LENGTE


class BestellingKlantnaamForm(TenantForm):
    naam = forms.CharField(
        max_length=MAX_NAAM_LENGTE,
        strip=True,
        error_messages={
            "required": _("De naam mag niet leeg zijn."),
            "max_length": _("De naam is te lang."),
        },
    )
