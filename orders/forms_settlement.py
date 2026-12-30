"""Formulier voor de afrekenkeuze bij afronden (docs/features/afrekenkeuze-bij-afronden.md)."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

from core.forms import TenantForm
from orders.models import NoRevenueReason
from orders.services import order_settlement as settlement

CHOICE_LABELS = (
    (settlement.CHOICE_CASH, _("Contant betaald")),
    (settlement.CHOICE_PIN, _("Gepind zonder kassa")),
    (settlement.CHOICE_ON_ACCOUNT, _("Op rekening")),
    (settlement.CHOICE_NO_REVENUE, _("Geen omzet")),
)


class OrderSettlementForm(TenantForm):
    """Hoe een niet-betaalde bestelling is afgerekend.

    De redenen komen uit de lijst van de eigen bakkerij; een reden van een andere
    bakkerij is hier geen geldige keuze.
    """

    settlement_choice = forms.ChoiceField(choices=CHOICE_LABELS)
    settlement_reason = forms.ModelChoiceField(
        queryset=NoRevenueReason.objects.none(), required=False
    )
    settlement_note = forms.CharField(required=False, max_length=255, strip=True)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if self.tenant is not None:
            self.fields["settlement_reason"].queryset = settlement.reasons_for(  # type: ignore[attr-defined]
                self.tenant
            )

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        if data.get("settlement_choice") != settlement.CHOICE_NO_REVENUE:
            return data
        if not data.get("settlement_reason") and not data.get("settlement_note"):
            raise forms.ValidationError(_("Kies een reden of vul in wat er aan de hand is."))
        return data


class NoRevenueReasonForm(TenantForm):
    """Eén reden toevoegen, hernoemen, of aan- en uitzetten (instellingen, tab Facturatie)."""

    ACTION_SAVE = "save"
    ACTION_TOGGLE = "toggle"

    reason = forms.ModelChoiceField(queryset=NoRevenueReason.objects.none(), required=False)
    name = forms.CharField(required=False, max_length=80, strip=True)
    action = forms.ChoiceField(choices=((ACTION_SAVE, ACTION_SAVE), (ACTION_TOGGLE, ACTION_TOGGLE)))

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if self.tenant is not None:
            self.fields["reason"].queryset = NoRevenueReason.objects.filter(  # type: ignore[attr-defined]
                tenant=self.tenant
            )

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        if data.get("action") == self.ACTION_TOGGLE and not data.get("reason"):
            raise forms.ValidationError(_("Deze reden bestaat niet (meer)."))
        if data.get("action") == self.ACTION_SAVE and not data.get("name"):
            raise forms.ValidationError(_("Vul een naam in."))
        return data
