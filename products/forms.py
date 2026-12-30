"""
Forms for product admin.
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from core.constants import EU_ALLERGEN_CODES, EU_ALLERGEN_LABELS, MAX_ORDER_CUTOFF_DAYS
from core.forms import TenantForm
from recipes.models import Recipe

from .models import PriceCategory, Product

# Build choices from EU_ALLERGENS constant
ALLERGEN_CHOICES: list[tuple[str, str]] = [
    (code, EU_ALLERGEN_LABELS[code]) for code in EU_ALLERGEN_CODES
]


class ProductAdminForm(forms.ModelForm[Product]):
    """
    Custom form for Product admin.

    Renders allergens as checkboxes instead of a JSON textarea.
    """

    allergens = forms.MultipleChoiceField(
        choices=ALLERGEN_CHOICES,
        widget=forms.CheckboxSelectMultiple,
        required=False,
        label="Allergenen (EU 1169/2011)",
        help_text="Vink de allergenen aan die in dit product voorkomen.",
    )

    class Meta:
        model = Product
        exclude = ["tenant"]

    def clean_allergens(self) -> list[str]:
        """Return selected allergens as a list of codes."""
        return list(self.cleaned_data.get("allergens", []))


class PriceCategoryForm(forms.ModelForm):  # type: ignore[type-arg]
    cutoff_time = forms.TimeField(
        required=False,
        input_formats=["%H:%M"],
        label=_("Besteltijd (cutoff)"),
    )
    order_cutoff_days = forms.IntegerField(
        required=False,
        min_value=0,
        max_value=MAX_ORDER_CUTOFF_DAYS,
        label=_("Besteltijd (dagen vooraf)"),
    )
    # Driewaardig: leeg = tenant-instelling, ja = klant kiest een dag, nee = op de post.
    bezorgdag_kiezen = forms.TypedChoiceField(
        required=False,
        choices=[("", "Tenant-instelling"), ("ja", "Klant kiest een dag"), ("nee", "Op de post")],
        coerce=lambda v: v == "ja",
        empty_value=None,
        label=_("Dag kiezen bij bezorgen"),
    )

    class Meta:
        model = PriceCategory
        fields = [
            "name",
            "slug",
            "is_active",
            "display_incl_vat",
            "display_order",
            "free_shipping_threshold",
            "minimum_order_amount",
            "fulfilment_mode",
            "bezorgdag_kiezen",
            "cutoff_time",
            "order_cutoff_days",
            "source_category",
            "discount_percentage",
        ]
        labels = {
            "name": _("Naam"),
            "slug": _("Slug"),
            "is_active": _("Actief"),
            "display_incl_vat": _("Toon inclusief BTW"),
            "display_order": _("Volgorde"),
            "cutoff_time": _("Besteltijd (cutoff)"),
            "order_cutoff_days": _("Besteltijd (dagen vooraf)"),
            "source_category": _("Broncategorie (afgeleid)"),
            "discount_percentage": _("Kortingspercentage"),
            "free_shipping_threshold": _("Gratis verzending vanaf"),
            "minimum_order_amount": _("Minimaal bestelbedrag"),
            "fulfilment_mode": _("Bezorgmodus"),
        }
        help_texts = {
            "slug": _("Wordt automatisch gegenereerd uit de naam."),
            "display_incl_vat": _("Uit = prijzen exclusief BTW (voor zakelijke klanten)"),
        }

    def __init__(
        self,
        *args: Any,
        tenant: Any = None,
        is_edit: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.is_edit = is_edit
        self.fields["slug"].required = False

        if is_edit:
            self.fields["slug"].disabled = True

        if tenant:
            fst = tenant.free_shipping_threshold
            self.fields["free_shipping_threshold"].help_text = (
                _("Leeg = standaard van de bakkerij (EUR %(bedrag)s)") % {"bedrag": fst}
                if fst
                else _("Leeg = standaard van de bakkerij (niet ingesteld)")
            )
            moa = tenant.minimum_order_amount
            self.fields["minimum_order_amount"].help_text = (
                _("Leeg = standaard van de bakkerij (EUR %(bedrag)s)") % {"bedrag": moa}
                if moa
                else _("Leeg = standaard van de bakkerij (niet ingesteld)")
            )
            ct = tenant.cutoff_time
            self.fields["cutoff_time"].help_text = (
                _("Leeg = standaard van de bakkerij (%(tijd)s)") % {"tijd": ct.strftime("%H:%M")}
                if ct
                else _("Leeg = standaard van de bakkerij (niet ingesteld)")
            )
            self.fields["order_cutoff_days"].help_text = ngettext(
                "Leeg = standaard van de bakkerij (%(dagen)s dag)",
                "Leeg = standaard van de bakkerij (%(dagen)s dagen)",
                tenant.order_cutoff_days,
            ) % {"dagen": tenant.order_cutoff_days}

    def clean_slug(self) -> str:
        if self.is_edit:
            return str(self.instance.slug)
        slug = self.cleaned_data.get("slug")
        if not slug:
            slug = slugify(self.cleaned_data.get("name", ""))
        return str(slug)


class PriceCategoryActionForm(TenantForm):
    """ID-only form voor update/reset_derived/delete acties op PriceCategory.

    Gebruikt voor alle 3 acties die alleen een category_id nodig hebben.
    Update gebruikt daarnaast nog PriceCategoryForm voor de velden zelf.
    """

    category_id = forms.IntegerField()
    # Alleen relevant voor de reset_derived-actie (keuze C): neem ook
    # variant-overrides mee terug naar automatisch. Default False = huidig
    # gedrag; update/delete negeren dit veld.
    include_variants = forms.BooleanField(required=False)


class ReceptVoorafForm(TenantForm):
    """``?recept=<id>`` op het nieuwe-productformulier ("Product koppelen" vanaf een recept).

    Geeft het actieve recept van deze bakkerij, of None: een recept van een andere bakkerij of een
    gearchiveerd recept wordt niet ingevuld (klikproef 9 dec).
    """

    recept = forms.IntegerField(required=False, min_value=1)

    def clean_recept(self) -> Recipe | None:
        pk = self.cleaned_data.get("recept")
        if pk is None or self.tenant is None:
            return None
        recept: Recipe | None = (
            Recipe.objects.for_tenant(self.tenant).filter(pk=pk, is_active=True).first()
        )
        return recept
