"""Elke kiezer pakt het verzendproduct per soort, nooit op alfabet (COMMIT_11).

Opzet: "Verzendkosten" (bezorgen, EUR 2,50 incl) en een actief "Brievenbuspakje"
(brievenbuspakje, EUR 3,95 incl) dat op naam eerder komt.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.urls import reverse

from core.services.bestelproces import update_shipping_fee
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import OrderCreatedVia
from orders.services.accounting_lines import ledger_category_for_line
from orders.services.order_create import OrderLineInput, create_order
from pricing.utils import incl_to_excl
from products.models import Product, ProductPrice
from recurring_orders.services.mandate_overview import _verzendkosten_regel
from recurring_orders.services.self_start import _heeft_verzendkostenproduct

ADRES = {
    "shipping_name": "Cafe",
    "shipping_address_1": "Marktplein 3",
    "shipping_postcode": "1234AB",
    "shipping_city": "Ergens",
}


class VerzendproductOpzet(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.verzend = self._verzendproduct("Verzendkosten", "bezorgen", "2.50")
        self.brief = self._verzendproduct("Brievenbuspakje", "brievenbuspakje", "3.95")
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Desem", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.brood, category=self.price_category, price=Decimal("4.00")
        )

    def _verzendproduct(self, naam: str, soort: str, incl: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=naam,
            sku=f"S-{soort}",
            is_active=True,
            is_shipping_fee=True,
            shipping_kind=soort,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=product,
            category=self.price_category,
            price=incl_to_excl(Decimal(incl), self.vat_laag.rate),
        )
        return product


class VerzendproductKeuzeTests(VerzendproductOpzet):
    def test_create_order_bezorging_rekent_bezorgen_product(self) -> None:
        order, _t = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.brood.pk, quantity=1)],
            fulfilment_type="delivery",
            payment_method="cod",
            tenant=self.tenant,
            delivery_date=date(2030, 1, 9),
            shipping_address=ADRES,
            created_via=OrderCreatedVia.WEBSHOP,
        )
        verzendregels = order.lines.filter(product__is_shipping_fee=True)
        self.assertEqual([r.product_id for r in verzendregels], [self.verzend.pk])
        self.assertEqual(ledger_category_for_line(verzendregels[0]), "8010")

    def test_mandaat_overzicht_kiest_bezorgen_product(self) -> None:
        regel = _verzendkosten_regel(
            self.tenant,
            self.customer,
            self.price_category,
            None,
            subtotaal_incl=Decimal("4.00"),
            incl_vat=True,
        )
        assert regel is not None
        self.assertEqual(regel.product_name, "Verzendkosten")

    def test_self_start_poort_kiest_bezorgen_product(self) -> None:
        self.assertTrue(_heeft_verzendkostenproduct(self.tenant))
        Product.objects.filter(pk=self.verzend.pk).update(is_active=False)
        # Alleen een brievenbuspakje: de poort zegt nee, net als create_order.
        self.assertFalse(_heeft_verzendkostenproduct(self.tenant))

    def test_geen_bezorgen_product_geen_stille_brievenbus(self) -> None:
        Product.objects.filter(pk=self.verzend.pk).update(is_active=False)
        with self.assertRaisesMessage(ValueError, "No active shipping fee product configured"):
            create_order(
                customer=self.customer,
                lines=[OrderLineInput(product_id=self.brood.pk, quantity=1)],
                fulfilment_type="delivery",
                payment_method="cod",
                tenant=self.tenant,
                delivery_date=date(2030, 1, 9),
                shipping_address=ADRES,
            )

    def test_settings_tab_toont_bezorgprijs(self) -> None:
        response = self.client.get(reverse("core:settings_tab", kwargs={"tab": "bestelproces"}))
        self.assertEqual(response.context["bedragvelden"]["shipping_fee_amount"]["waarde"], "2,50")


class VerzendproductKeuzeTenantTests(TwoTenantTestCase):
    def test_update_raakt_andere_tenant_niet(self) -> None:
        andere = Product.objects.create(
            tenant=self.other_tenant,
            name="Verzendkosten",
            sku="S-x",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.other_vat_laag,
        )
        ProductPrice.objects.create(
            product=andere, category=self.other_price_category, price=Decimal("1.00")
        )
        update_shipping_fee(self.tenant, Decimal("9.00"))
        self.assertEqual(ProductPrice.objects.get(product=andere).price, Decimal("1.00"))
