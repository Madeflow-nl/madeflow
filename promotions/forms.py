"""Forms voor de settings-tab "Actiecodes" (docs/features/actiecodes.md)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django import forms
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _

from core.forms import TenantForm
from products.models import Product
from promotions.codes import PROMO_CODE_PATTERN, normalize_promo_code
from promotions.models import PromoCode
from promotions.models.promo_code import MAX_REWARD_QUANTITY
from vouchers.services.codes import is_voucher_code

CODE_ERROR = _("Een code bestaat uit 3 tot 32 letters en cijfers.")
CODE_IS_VOUCHER = _("Deze code is al een cadeaubon. Kies een andere code.")
REWARD_QUANTITY_ERROR = format_lazy(
    _("Het aantal stuks is 1 tot en met {max}."), max=MAX_REWARD_QUANTITY
)
# Per soort het veld dat de bakker invult (docs/features/actiecodes.md, Korting).
KIND_FIELDS = {
    PromoCode.KIND_PRODUCT: "reward_product",
    PromoCode.KIND_EUR: "discount_amount",
    PromoCode.KIND_PCT: "discount_percentage",
    PromoCode.KIND_SATS: "discount_sats",
}
KIND_REQUIRED = {
    "reward_product": _("Kies het product dat de klant cadeau krijgt."),
    "discount_amount": _("Vul een kortingsbedrag hoger dan € 0 in."),
    "discount_percentage": _("Vul een percentage van meer dan 0 en hooguit 100 in."),
    "discount_sats": _("Vul een aantal sats hoger dan 0 in."),
}


def reward_choices(tenant: Any) -> Any:
    """Te kiezen cadeauproducten: actief, niet gearchiveerd, geen verzendproduct, eigen tenant."""
    return (
        Product.objects.for_tenant(tenant)
        .filter(is_active=True, is_archived=False, is_shipping_fee=False)
        .select_related("parent")
        .order_by("name", "variant_name")
    )


class RewardProductField(forms.ModelChoiceField):  # type: ignore[type-arg]
    def label_from_instance(self, obj: Product) -> str:
        return f"{obj.name} ({obj.variant_name})" if obj.variant_name else obj.name


class PromoCodeForm(TenantForm):
    """Aanmaken en wijzigen van een actiecode (item_id leeg = nieuw)."""

    item_id = forms.IntegerField(required=False)
    code = forms.CharField(max_length=40)
    # Leeg = cadeau (oude formulieren sturen geen soort mee).
    kind = forms.ChoiceField(choices=PromoCode.KIND_CHOICES, required=False)
    reward_product = RewardProductField(queryset=Product.objects.none(), required=False)
    # Leeg = 1 stuk (oude formulieren sturen geen aantal mee).
    reward_quantity = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=MAX_REWARD_QUANTITY,
        error_messages={
            "min_value": REWARD_QUANTITY_ERROR,
            "max_value": REWARD_QUANTITY_ERROR,
        },
    )
    discount_amount = forms.DecimalField(
        required=False,
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.01"),
        error_messages={"min_value": KIND_REQUIRED["discount_amount"]},
    )
    discount_percentage = forms.DecimalField(
        required=False,
        max_digits=5,
        decimal_places=2,
        min_value=Decimal("0.01"),
        max_value=Decimal("100"),
        error_messages={
            "min_value": KIND_REQUIRED["discount_percentage"],
            "max_value": KIND_REQUIRED["discount_percentage"],
        },
    )
    discount_sats = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=2_100_000_000,
        error_messages={"min_value": KIND_REQUIRED["discount_sats"]},
    )
    min_amount_incl = forms.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.00"))
    starts_on = forms.DateField()
    ends_on = forms.DateField()
    is_active = forms.BooleanField(required=False)
    max_uses = forms.IntegerField(
        required=False,
        min_value=1,
        error_messages={
            "min_value": _("Maximaal aantal keer is minstens 1, of leeg voor onbeperkt.")
        },
    )
    allows_post = forms.BooleanField(required=False)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["reward_product"].queryset = reward_choices(self.tenant)  # type: ignore[attr-defined]

    def clean_kind(self) -> str:
        return str(self.cleaned_data.get("kind") or PromoCode.KIND_PRODUCT)

    def clean_reward_product(self) -> Product | None:
        from promotions.models.promo_code import reward_product_problem

        product: Product | None = self.cleaned_data.get("reward_product")
        if product is None:
            return None
        problem = reward_product_problem(product, self.tenant.pk)  # type: ignore[union-attr]
        if problem:
            raise forms.ValidationError(problem)
        return product

    def clean_code(self) -> str:
        code = normalize_promo_code(self.cleaned_data.get("code") or "")
        if not PROMO_CODE_PATTERN.match(code):
            raise forms.ValidationError(CODE_ERROR)
        if self.tenant is not None and is_voucher_code(self.tenant, code):
            raise forms.ValidationError(CODE_IS_VOUCHER)
        return code

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        start, end = data.get("starts_on"), data.get("ends_on")
        if start and end and end < start:
            self.add_error("ends_on", _("De einddatum moet op of na de startdatum liggen."))
        own = KIND_FIELDS.get(str(data.get("kind") or PromoCode.KIND_PRODUCT))
        for field in KIND_FIELDS.values():
            if field != own:
                data[field] = None  # velden van een andere soort vallen weg
            elif data.get(field) is None and field not in self.errors:
                self.add_error(field, KIND_REQUIRED[field])
        return data


class PromoCodeActionForm(TenantForm):
    """ID-only form voor aan/uit en verwijderen."""

    item_id = forms.IntegerField()


class PromoLinkForm(forms.Form):
    """Deeplink ``?code=X`` op de webshop; een ongeldige code is geen fout, maar geen code."""

    code = forms.CharField(max_length=40, required=False)

    def promo_code(self) -> str:
        """De genormaliseerde code, of leeg bij niets, te lang of verkeerde tekens."""
        if not self.is_valid():
            return ""
        code = normalize_promo_code(self.cleaned_data.get("code") or "")
        return code if PROMO_CODE_PATTERN.match(code) else ""
