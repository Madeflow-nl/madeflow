"""Formulieren van de integrations-app (docs/features/verzendkoppeling.md)."""

from __future__ import annotations

from typing import Any

from django import forms

from core.forms import TenantForm
from integrations.vervoerders.registry import beschikbare_providers


class VervoerderKoppelingForm(TenantForm):
    """Koppelen: provider uit de registry en een API-key (nooit teruggerenderd)."""

    provider = forms.ChoiceField(choices=[])
    api_key = forms.CharField(
        max_length=500, strip=True, widget=forms.PasswordInput(render_value=False)
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        provider = self.fields["provider"]
        assert isinstance(provider, forms.ChoiceField)
        provider.choices = beschikbare_providers()


class LabelActieForm(TenantForm):
    """Labels maken of printen voor geselecteerde bestellingen van deze bakkerij."""

    ACTIES = [("label_maken", "Labels maken"), ("printen", "Labels en pakbonnen printen")]

    actie = forms.ChoiceField(choices=ACTIES)
    orders: forms.ModelMultipleChoiceField[Any] = forms.ModelMultipleChoiceField(
        queryset=None,
        error_messages={"required": "Kies eerst een of meer bestellingen."},
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        from orders.models import Order

        super().__init__(*args, **kwargs)
        veld = self.fields["orders"]
        assert isinstance(veld, forms.ModelMultipleChoiceField)
        veld.queryset = (
            Order.objects.for_tenant(self.tenant) if self.tenant else Order.objects.none()
        )


class HuisstijllabelForm(TenantForm):
    """Kaart "Huisstijllabel": aan/uit en de versiering (PNG, staand A5).

    De eisen staan in ``controleer_versiering``; ``sla_huisstijl_op`` toetst ze opnieuw.
    """

    aan = forms.BooleanField(required=False)
    versiering = forms.FileField(required=False)
    versiering_verwijderen = forms.BooleanField(required=False)

    def clean_versiering(self) -> Any:
        from integrations.services.label_huisstijl import controleer_versiering

        bestand = self.cleaned_data.get("versiering")
        if bestand:
            controleer_versiering(bestand)
            bestand.seek(0)
        return bestand


class VervoerderWebhookHookForm(forms.Form):
    """Eén hook uit een vervoerder-webhook (MyParcel-vorm).

    MyParcel stuurt bij ``shipment_status_change`` per hook ``shipment_id``,
    ``status`` (getal) en ``barcode``, zonder eventnaam (developer.myparcel.nl,
    "Webhook object definitions"). Een labelhook (``shipment_ids``, status als
    tekst) is geen statuswijziging: labels halen we zelf op.

    Cross-domain op madeflow.nl: geen request.tenant, de tenant volgt uit
    ``publiek_id`` + token in de URL. Daarom ``forms.Form``, geen ``TenantForm``.
    """

    shipment_id = forms.CharField(max_length=64)
    status = forms.IntegerField(min_value=0, max_value=999)
    barcode = forms.CharField(required=False, max_length=64)
