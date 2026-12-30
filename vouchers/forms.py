"""Formulieren van de backoffice-tab Cadeaubonnen (Instellingen, alleen de eigenaar)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from core.constants import GIFT_VOUCHER_LEDGER_CATEGORY
from core.forms import BedragField, TenantForm

if TYPE_CHECKING:
    from django.db.models import QuerySet

    from core.models import Tenant
    from products.models import ProductCategory

MIN_VALID_MONTHS = 24
MAX_VALID_MONTHS = 120
MAX_IMPORT_AMOUNT = Decimal("1000.00")


class VoucherSettingsForm(TenantForm):
    """Cadeaubonnen aan of uit, en hoe lang een nieuwe bon geldt (leeg = onbeperkt)."""

    enabled = forms.BooleanField(required=False)
    valid_months = forms.IntegerField(
        required=False,
        min_value=MIN_VALID_MONTHS,
        max_value=MAX_VALID_MONTHS,
        error_messages={
            "min_value": _("Een cadeaubon is minimaal 24 maanden geldig."),
            "max_value": _("Vul hooguit 120 maanden in, of laat het veld leeg voor onbeperkt."),
        },
    )
    # Categorieën waarvan de producten een bon voor één btw-tarief zijn (enkelvoudig).
    single_purpose: forms.ModelMultipleChoiceField[ProductCategory] = (
        forms.ModelMultipleChoiceField(
            queryset=None,
            required=False,
            error_messages={"invalid_choice": _("Kies een categorie van deze zaak.")},
        )
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        field = self.fields["single_purpose"]
        assert isinstance(field, forms.ModelMultipleChoiceField)
        field.queryset = single_purpose_choices(self.tenant)


def single_purpose_choices(tenant: Tenant | None) -> QuerySet[ProductCategory]:
    """Categorieën die een enkelvoudige bon kunnen zijn: niet die van de gewone bon (tegoed)."""
    from products.models import ProductCategory

    if tenant is None:
        return ProductCategory.objects.none()
    categories: QuerySet[ProductCategory] = (
        ProductCategory.objects.for_tenant(tenant)
        .exclude(ledger_category=GIFT_VOUCHER_LEDGER_CATEGORY)
        .order_by("display_order", "name")
    )
    return categories


class VoucherActionForm(TenantForm):
    """Een bon blokkeren of deblokkeren."""

    item_id = forms.IntegerField(min_value=1)


class VoucherPageForm(TenantForm):
    """Welke pagina van de bonnenlijst; alles wat geen geldig nummer is wordt pagina 1."""

    pagina = forms.IntegerField(min_value=1, required=False)

    def page(self) -> int:
        return (self.cleaned_data.get("pagina") or 1) if self.is_valid() else 1


class VoucherImportForm(TenantForm):
    """Een bon uit de vorige kassa overnemen: het saldo en eventueel tot wanneer hij geldt."""

    amount = BedragField(
        min_value=Decimal("0.01"),
        max_value=MAX_IMPORT_AMOUNT,
        error_messages={
            "required": _("Vul het saldo van de bon in."),
            "min_value": _("Het saldo moet hoger zijn dan € 0."),
            "max_value": _("Een bon is hooguit € 1.000."),
        },
    )
    valid_until = forms.DateField(required=False)

    def clean_valid_until(self) -> date | None:
        dag: date | None = self.cleaned_data.get("valid_until")
        if dag is not None and dag < timezone.localdate():
            raise forms.ValidationError(_("De laatste dag ligt in het verleden."))
        return dag
