"""Gratis is gratis: 100% korting maakt ook opties en tekst-toeslag nul (besluit van de productowner, vondst 1).

Bij een account met ``discount_percentage`` 100 telt ``discount_includes_options`` als aan en
krijgt ook de tekst-toeslag korting. Verzendkosten volgen ``discount_includes_shipping``
(bezorgen is geen nulpad, besluit 1a). Onder 100% verandert er niets.

De centrale plek is ``pricing.services`` (``optiekorting_geldt``, ``tekst_toeslag``);
de orderregel (webshop, checkout, generator), het overzicht van de vaste bestelling
en de catalogus rekenen ermee.
"""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from orders.services.order_line_pricing import _price_product_line
from pricing.services import optiekorting_geldt, tekst_toeslag
from products.models import Product, ProductOption, ProductPrice


class _Basis(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.account = CustomerAccount.objects.create(
            user=User.objects.create_user(username="vol", password="pw"),
            customer=self.customer,
            tenant=self.tenant,
            discount_percentage=Decimal("100.00"),
            discount_includes_options=False,
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Taart",
            vat_category=self.vat_laag,
            is_active=True,
            allows_custom_text=True,
            custom_text_fee=Decimal("1.00"),
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("10.00")
        )
        self.optie = ProductOption.objects.create(
            product=self.product, name="Extra room", price_adjustment=Decimal("2.00")
        )

    def _regel(self) -> object:
        return _price_product_line(
            self.product, 1, self.price_category, [self.optie.pk], "Voor Els", self.account
        )


class HelpersTests(_Basis):
    def test_volle_korting_telt_als_optiekorting(self) -> None:
        self.assertTrue(optiekorting_geldt(self.account))

    def test_onder_volle_korting_volgt_het_vinkje(self) -> None:
        self.account.discount_percentage = Decimal("50.00")
        self.assertFalse(optiekorting_geldt(self.account))
        self.account.discount_includes_options = True
        self.assertTrue(optiekorting_geldt(self.account))

    def test_tekst_toeslag_is_nul_bij_volle_korting(self) -> None:
        self.assertEqual(tekst_toeslag(self.product, self.account), Decimal("0.00"))

    def test_tekst_toeslag_blijft_onder_volle_korting(self) -> None:
        self.account.discount_percentage = Decimal("50.00")
        self.assertEqual(tekst_toeslag(self.product, self.account), Decimal("1.00"))
        self.assertEqual(tekst_toeslag(self.product, None), Decimal("1.00"))


class OrderregelTests(_Basis):
    def test_volle_korting_maakt_product_optie_en_tekst_nul(self) -> None:
        regel = self._regel()
        self.assertEqual(regel.unit_price, Decimal("0.00"))  # type: ignore[attr-defined]
        self.assertEqual(regel.total_price, Decimal("0.00"))  # type: ignore[attr-defined]

    def test_vijftig_procent_met_optie_en_tekst_blijft_ongewijzigd(self) -> None:
        """Product 10 -> 5, optie 2 zonder optiekorting, tekst 1 zonder korting: 8 excl."""
        self.account.discount_percentage = Decimal("50.00")
        self.account.save(update_fields=["discount_percentage"])
        regel = self._regel()
        self.assertEqual(regel.unit_price, Decimal("8.00"))  # type: ignore[attr-defined]


class OverzichtEnCatalogusTests(_Basis):
    def test_overzicht_van_een_bestelling_met_optie_en_tekst_is_nul(self) -> None:
        from recurring_orders.services.mandate_overview import build_order_overview

        location = PickupLocation.objects.create(tenant=self.tenant, name="B", address="x")
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
            fulfilment_type="pickup",
            pickup_date=timezone.localdate(),
            pickup_location=location,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("0.00"),
            total_price=Decimal("0.00"),
            total_tax=Decimal("0.00"),
            tax_rate=Decimal("0.0900"),
            selected_options=[{"id": str(self.optie.pk), "name": "Extra room", "price": "0"}],
            custom_text="Voor Els",
        )
        self.assertEqual(build_order_overview(order, self.customer).total, Decimal("0.00"))

    def test_catalogus_toont_optie_en_tekst_gratis(self) -> None:
        from api.serializers.webshop_catalog import ProductSerializer, WebshopOptionSerializer

        context = {
            "account": self.account,
            "price_category": self.price_category,
            "display_incl_vat": True,
        }
        self.assertEqual(
            WebshopOptionSerializer(self.optie, context=context).data["price_adjustment"], "0.00"
        )
        self.assertEqual(
            Decimal(ProductSerializer(self.product, context=context).data["custom_text_fee"]),
            Decimal("0.00"),
        )
