"""Karakterisering van de gedeelde regelprijsberekening (cadeau COMMIT_19).

De berekening verhuisde uit ``order_create`` naar ``order_line_pricing`` zodat een
serverquote dezelfde bedragen kan rekenen als de orderregelschrijver. Deze tests
leggen de bedragen vast: btw-afronding B2C en B2B, opties, teksttoeslag,
klantkorting en de fail-closed fouten.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.services import order_create
from orders.services.order_line_pricing import _price_product_line
from products.models import PriceCategory, Product, ProductOption, ProductPrice


class PriceProductLineTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.zakelijk = PriceCategory.objects.create(
            tenant=self.tenant, name="Zakelijk", slug="zakelijk", display_incl_vat=False
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            vat_category=self.vat_laag,
            allows_custom_text=True,
            custom_text_fee=Decimal("1.00"),
        )
        for category in (self.price_category, self.zakelijk):
            ProductPrice.objects.create(
                product=self.product, category=category, price=Decimal("2.00")
            )
        self.option = ProductOption.objects.create(
            product=self.product, name="Gesneden", price_adjustment=Decimal("0.50")
        )

    def test_b2c_rounds_incl_per_unit_with_option_and_text(self) -> None:
        priced = _price_product_line(
            self.product, 3, self.price_category, [self.option.id], "Voor opa"
        )

        self.assertEqual(priced.unit_price, Decimal("3.50"))
        self.assertEqual(priced.total_price, Decimal("10.51"))
        self.assertEqual(priced.total_tax, Decimal("0.95"))
        self.assertEqual(priced.tax_rate, Decimal("0.09"))
        self.assertEqual(priced.unit_price_incl, Decimal("2.18"))
        self.assertEqual(priced.custom_text_fee_incl, Decimal("1.09"))
        self.assertEqual(
            priced.selected_options,
            [
                {
                    "id": str(self.option.id),
                    "name": "Gesneden",
                    "price": "0.50",
                    "lijst_id": self.option.lijst_id,
                    "lijst": "Opties",
                    "aantal": 1,
                    "getal": None,
                    "price_incl": "0.55",
                }
            ],
        )

    def test_b2b_taxes_the_excl_line_total_without_incl_snapshots(self) -> None:
        priced = _price_product_line(self.product, 3, self.zakelijk)

        self.assertEqual(priced.unit_price, Decimal("2.00"))
        self.assertEqual(priced.total_price, Decimal("6.00"))
        self.assertEqual(priced.total_tax, Decimal("0.54"))
        self.assertIsNone(priced.unit_price_incl)
        self.assertIsNone(priced.custom_text_fee_incl)
        self.assertEqual(priced.selected_options, [])

    def test_blank_text_adds_no_fee(self) -> None:
        priced = _price_product_line(self.product, 1, self.zakelijk, custom_text="   ")

        self.assertEqual(priced.unit_price, Decimal("2.00"))

    def test_account_discount_hits_price_and_options_when_toggled(self) -> None:
        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            discount_percentage=Decimal("10"),
            discount_includes_options=True,
        )

        priced = _price_product_line(
            self.product, 1, self.zakelijk, [self.option.id], account=account
        )

        self.assertEqual(priced.unit_price, Decimal("2.25"))
        self.assertEqual(priced.selected_options[0]["price"], "0.45")

    def test_missing_price_fails_closed(self) -> None:
        other = Product.objects.create(
            tenant=self.tenant, name="Zonder prijs", vat_category=self.vat_laag
        )

        with self.assertRaisesMessage(ValidationError, "Geen prijs gevonden"):
            _price_product_line(other, 1, self.price_category)

    def test_unavailable_price_names_the_category(self) -> None:
        ProductPrice.objects.filter(product=self.product, category=self.zakelijk).update(
            is_available=False
        )

        with self.assertRaisesMessage(ValidationError, "niet beschikbaar voor categorie"):
            _price_product_line(self.product, 1, self.zakelijk)

    def test_order_create_keeps_reexporting_the_helpers(self) -> None:
        # Bestaande callers en documentatie verwijzen naar order_create.
        from orders.services import order_line_pricing

        self.assertIs(order_create._get_product_price, order_line_pricing._get_product_price)
        self.assertIs(
            order_create._calculate_line_prices, order_line_pricing._calculate_line_prices
        )
        self.assertIs(
            order_create._resolve_selected_options, order_line_pricing._resolve_selected_options
        )
