"""Form voor het samenvoegen van twee klanten (docs/features/klanten-samenvoegen.md)."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext as _

from core.forms import TenantForm
from customers.models import Customer


class CustomerMergeForm(TenantForm):
    """Met welke klant ``bron_id`` wordt samengevoegd: het doel dat overblijft.

    Buitendeur voor zowel het bevestigscherm (GET) als de bevestiging (POST). Het
    doel moet een andere klant van dezelfde bakkerij zijn; een onbekende of vreemde
    klant is een harde fout, zodat er nooit iets naar een andere bakkerij verhuist.
    De inhoudelijke blokkades (account, machtiging, vaste bestelling) zitten in de
    service en gelden daar opnieuw.
    """

    doel = forms.IntegerField(min_value=1)

    def __init__(self, *args: Any, bron_id: int, **kwargs: Any) -> None:
        self.bron_id = bron_id
        self.doel_klant: Customer | None = None
        super().__init__(*args, **kwargs)

    def clean_doel(self) -> int:
        doel_id = int(self.cleaned_data["doel"])
        if self.tenant is None or doel_id == self.bron_id:
            raise forms.ValidationError(_("Kies een andere klant om mee samen te voegen."))
        self.doel_klant = Customer.objects.for_tenant(self.tenant).filter(pk=doel_id).first()
        if self.doel_klant is None:
            raise forms.ValidationError(_("Deze klant bestaat niet."))
        return doel_id
