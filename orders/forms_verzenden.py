"""Buitendeur voor de verzendacties van de bakker (docs/features/verzendkoppeling.md)."""

from __future__ import annotations

import re
from typing import Any

from django import forms
from django.utils.translation import gettext, gettext_lazy

from core.forms import TenantForm


class IngepaktForm(TenantForm):
    """Een of meer bestellingen van deze bakkerij als ingepakt melden."""

    orders: forms.ModelMultipleChoiceField[Any] = forms.ModelMultipleChoiceField(
        queryset=None,
        error_messages={"required": gettext_lazy("Kies eerst een of meer bestellingen.")},
    )
    # Waar de bakker na een gewone POST terugkomt; de view toetst het met
    # url_has_allowed_host_and_scheme.
    next = forms.CharField(required=False, max_length=500)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        from orders.models import Order

        super().__init__(*args, **kwargs)
        veld = self.fields["orders"]
        assert isinstance(veld, forms.ModelMultipleChoiceField)
        veld.queryset = (
            Order.objects.for_tenant(self.tenant) if self.tenant else Order.objects.none()
        )


class PerPostFilterForm(forms.Form):
    """Substap van het orderlijst-filter "Per post" (gesloten keuze, leeg = te doen)."""

    STAPPEN = [("te_doen", "Te doen"), ("onderweg", "Onderweg"), ("bezorgd", "Bezorgd")]

    stap = forms.ChoiceField(choices=STAPPEN, required=False)

    def gekozen_stap(self) -> str:
        """De gekozen substap; ongeldig of leeg = ``""`` (alle post-bestellingen)."""
        if self.is_valid() and self.cleaned_data["stap"]:
            return str(self.cleaned_data["stap"])
        return ""


class VerzendActieForm(TenantForm):
    """Ingepakt melden of labels maken voor bestellingen van deze bakkerij (lijst en detail)."""

    ACTIES = [("ingepakt", "Ingepakt"), ("label_maken", "Labels maken"), ("bezorgd", "Bezorgd")]

    actie = forms.ChoiceField(choices=ACTIES)
    # Vanaf de orderdetail (gewone POST): terug naar deze pagina, getoetst in de view.
    next = forms.CharField(required=False, max_length=500)
    orders: forms.ModelMultipleChoiceField[Any] = forms.ModelMultipleChoiceField(
        queryset=None,
        error_messages={"required": gettext_lazy("Kies eerst een of meer bestellingen.")},
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        from orders.models import Order

        super().__init__(*args, **kwargs)
        veld = self.fields["orders"]
        assert isinstance(veld, forms.ModelMultipleChoiceField)
        veld.queryset = (
            Order.objects.for_tenant(self.tenant) if self.tenant else Order.objects.none()
        )


_POSTCODE = re.compile(r"^\s*(\d{4})\s*([A-Za-z]{2})\s*$")
_HUISNUMMER = re.compile(r"^[1-9]\d{0,4}$")


class AdresAanvullenForm(TenantForm):
    """Het verzendadres van een post-bestelling aanvullen in de orderlijst (NL)."""

    order: forms.ModelChoiceField[Any] = forms.ModelChoiceField(queryset=None)
    straat = forms.CharField(max_length=200, strip=True)
    huisnummer = forms.CharField(max_length=5, strip=True)
    toevoeging = forms.CharField(max_length=10, strip=True, required=False)
    postcode = forms.CharField(max_length=10, strip=True)
    plaats = forms.CharField(max_length=100, strip=True)
    next = forms.CharField(required=False, max_length=500)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        from orders.models import Order

        super().__init__(*args, **kwargs)
        veld = self.fields["order"]
        assert isinstance(veld, forms.ModelChoiceField)
        veld.queryset = (
            Order.objects.for_tenant(self.tenant) if self.tenant else Order.objects.none()
        )

    def clean_huisnummer(self) -> str:
        nummer: str = self.cleaned_data["huisnummer"]
        if not _HUISNUMMER.match(nummer):
            raise forms.ValidationError(gettext("Vul alleen het huisnummer in, bijvoorbeeld 12."))
        return nummer

    def clean_postcode(self) -> str:
        match = _POSTCODE.match(self.cleaned_data["postcode"])
        if not match:
            raise forms.ValidationError(
                gettext("Vul een Nederlandse postcode in, bijvoorbeeld 1234 AB.")
            )
        return f"{match.group(1)}{match.group(2).upper()}"


MAX_STATUS_IDS = 50


class _IdLijstField(forms.Field):
    """Herhaalde query-parameter (``ids=1&ids=2``) als lijst ints, hooguit 50."""

    widget = forms.MultipleHiddenInput

    def to_python(self, value: Any) -> list[int]:
        try:
            ids = [int(waarde) for waarde in (value or [])]
        except (TypeError, ValueError) as exc:
            raise forms.ValidationError(gettext("Ongeldige bestelling.")) from exc
        if len(ids) > MAX_STATUS_IDS:
            raise forms.ValidationError(
                gettext("Hooguit %(aantal)s bestellingen tegelijk.") % {"aantal": MAX_STATUS_IDS}
            )
        return ids


class VerzendStatusForm(forms.Form):
    """Welke rijen de orderlijst wil verversen (status-polling)."""

    ids = _IdLijstField()


class VerzondenForm(TenantForm):
    """Zonder koppeling: een post-bestelling zelf als verzonden melden, T&T-code optioneel."""

    order: forms.ModelChoiceField[Any] = forms.ModelChoiceField(queryset=None)
    track_trace_code = forms.CharField(max_length=100, required=False, strip=True)
    next = forms.CharField(required=False, max_length=500)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        from orders.models import Order

        super().__init__(*args, **kwargs)
        veld = self.fields["order"]
        assert isinstance(veld, forms.ModelChoiceField)
        veld.queryset = (
            Order.objects.for_tenant(self.tenant) if self.tenant else Order.objects.none()
        )

    def clean_track_trace_code(self) -> str:
        code: str = self.cleaned_data["track_trace_code"]
        return code.replace(" ", "").upper()
