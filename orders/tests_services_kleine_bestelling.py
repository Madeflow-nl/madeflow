"""Toeslag kleine bestelling bij bestellen (docs/features/kleine-bestelling-toeslag.md).

Geldpad: deze tests leggen vast wanneer de toeslagregel er komt en wat hij kost.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError

from accounts.models import CustomerAccount
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, PickupLocation
from orders.services.kleine_bestelling import (
    tel_stuks,
    toeslag_instelling,
    toeslag_voor_weergave,
    voeg_toeslag_toe,
)
from orders.services.order_create import OrderLineInput, create_order
from orders.services.order_line_pricing import price_toeslag_unit
from pricing.utils import incl_to_excl
from products.models import PriceCategory, Product, ProductPrice
from products.services.verzendproduct import ensure_toeslagproduct
from products.utils import ensure_shipping_product
from recurring_orders.services import generate_due_order
from recurring_orders.tests_services_generate_bezorging import _BezorgAfspraakBase

BEZORGDAG = date(2026, 5, 8)
ADRES = {
    "billing_name": "Ineke",
    "billing_email": "ineke@example.com",
    "billing_address_1": "Dorpsstraat 1",
    "billing_postcode": "1234AB",
    "billing_city": "Dorp",
    "billing_country": "NL",
    "shipping_name": "Ineke",
    "shipping_address_1": "Dorpsstraat 1",
    "shipping_postcode": "1234AB",
    "shipping_city": "Dorp",
    "shipping_country": "NL",
}


class _ToeslagBase(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Brood", sku="BR1", is_active=True, vat_category=self.vat_laag
        )
        # ProductPrice is excl; de klant ziet 3,00 en 2,50 incl (9%).
        ProductPrice.objects.create(
            product=self.brood,
            category=self.price_category,
            price=incl_to_excl(Decimal("3.00"), self.vat_laag.rate),
        )
        self.bezorgen = ensure_shipping_product(self.tenant)
        Product.objects.filter(pk=self.bezorgen.pk).update(vat_category=self.vat_laag)
        ProductPrice.objects.filter(product=self.bezorgen, category=self.price_category).update(
            price=incl_to_excl(Decimal("2.50"), self.vat_laag.rate)
        )
        self.locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            small_order_threshold=15,
            small_order_fee=Decimal("5.00"),
        )
        self.client.force_login(self.user)

    def _bestel(
        self, stuks: int, *, account: CustomerAccount | None = None, **extra: object
    ) -> Order:
        kwargs: dict[str, object] = {
            "fulfilment_type": "delivery",
            "delivery_date": BEZORGDAG,
            "shipping_address": ADRES,
        }
        kwargs.update(extra)
        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.brood.pk, quantity=stuks)],
            payment_method="cod",
            tenant=self.tenant,
            account=self.account if account is None else account,
            **kwargs,  # type: ignore[arg-type]
        )
        return order

    def _toeslagregels(self, order: Order) -> list[Decimal]:
        regels = order.lines.filter(product__shipping_kind="kleine_bestelling")
        return [r.total_price + (r.total_tax or Decimal("0")) for r in regels]


class ToeslagBijBestellenTests(_ToeslagBase):
    def test_onder_de_grens_een_toeslag_van_vijf_euro(self) -> None:
        order = self._bestel(14)
        self.assertEqual(self._toeslagregels(order), [Decimal("5.00")])

    def test_precies_op_de_grens_geen_toeslag(self) -> None:
        self.assertEqual(self._toeslagregels(self._bestel(15)), [])

    def test_afhalen_geen_toeslag(self) -> None:
        order = self._bestel(
            3,
            fulfilment_type="pickup",
            delivery_date=None,
            shipping_address=None,
            pickup_date=BEZORGDAG,
            pickup_location=self.locatie,
        )
        self.assertEqual(self._toeslagregels(order), [])

    def test_zonder_account_geen_toeslag(self) -> None:
        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.brood.pk, quantity=3)],
            fulfilment_type="delivery",
            payment_method="cod",
            delivery_date=BEZORGDAG,
            shipping_address=ADRES,
            tenant=self.tenant,
        )
        self.assertEqual(self._toeslagregels(order), [])

    def test_half_ingesteld_geen_toeslag(self) -> None:
        for grens, bedrag in ((15, None), (None, Decimal("5.00")), (0, Decimal("5.00"))):
            with self.subTest(grens=grens, bedrag=bedrag):
                self.account.small_order_threshold = grens
                self.account.small_order_fee = bedrag
                self.account.save()
                self.assertEqual(self._toeslagregels(self._bestel(3)), [])

    def test_bezorgkosten_komen_erbij_en_tellen_niet_als_stuk(self) -> None:
        order = self._bestel(14)
        bezorg = order.lines.get(product=self.bezorgen)
        self.assertEqual(bezorg.total_price + (bezorg.total_tax or Decimal("0")), Decimal("2.50"))
        self.assertEqual(tel_stuks(order.lines.select_related("product")), 14)

    def test_order_totaal_bevat_de_toeslag(self) -> None:
        order = self._bestel(14)
        self.assertEqual(order.total, Decimal("42.00") + Decimal("2.50") + Decimal("5.00"))

    def test_blijft_staan_boven_gratis_verzenddrempel(self) -> None:
        self.account.free_shipping_threshold_override = Decimal("10.00")
        self.account.save()
        order = self._bestel(14)
        self.assertFalse(order.lines.filter(product=self.bezorgen).exists())
        self.assertEqual(self._toeslagregels(order), [Decimal("5.00")])

    def test_nooit_klantkorting_op_de_toeslag(self) -> None:
        self.account.discount_percentage = Decimal("10")
        self.account.discount_includes_shipping = True
        self.account.save()
        self.assertEqual(self._toeslagregels(self._bestel(14)), [Decimal("5.00")])

    def test_btw_van_het_toeslagproduct(self) -> None:
        order = self._bestel(14)
        regel = order.lines.get(product__shipping_kind="kleine_bestelling")
        self.assertEqual(regel.tax_rate, Decimal("0.09"))
        self.assertEqual(regel.quantity, 1)

    def test_toeslagproduct_zonder_btw_weigert_de_order(self) -> None:
        Product.objects.filter(pk=ensure_toeslagproduct(self.tenant).pk).update(vat_category=None)
        with self.assertRaises(ValidationError):
            self._bestel(3)
        self.assertFalse(Order.objects.filter(customer=self.customer).exists())


class ToeslagVasteBestellingTests(_BezorgAfspraakBase):
    def test_vaste_bezorgafspraak_krijgt_de_toeslag(self) -> None:
        account = self.customer.customeraccount
        account.small_order_threshold = 15
        account.small_order_fee = Decimal("5.00")
        account.save()
        order = generate_due_order(self._afspraak_met_eigen_adres())
        assert order is not None
        regels = order.lines.filter(product__shipping_kind="kleine_bestelling")
        self.assertEqual(
            [r.total_price + (r.total_tax or Decimal("0")) for r in regels], [Decimal("5.00")]
        )


class PriceToeslagUnitTests(MadeFlowTestCase):
    def test_vijf_euro_incl_wordt_excl_plus_btw(self) -> None:
        product = ensure_toeslagproduct(self.tenant)
        priced = price_toeslag_unit(product, self.price_category, Decimal("5.00"))
        self.assertEqual(priced.total_price + priced.total_tax, Decimal("5.00"))
        self.assertEqual(priced.tax_rate, Decimal("0.09"))
        self.assertEqual(priced.unit_price_incl, Decimal("5.00"))

    def test_excl_categorie_zelfde_bedrag_incl(self) -> None:
        excl = PriceCategory.objects.create(
            tenant=self.tenant, slug="b2b", name="B2B", display_incl_vat=False
        )
        priced = price_toeslag_unit(ensure_toeslagproduct(self.tenant), excl, Decimal("5.00"))
        self.assertEqual(priced.total_price + priced.total_tax, Decimal("5.00"))
        self.assertIsNone(priced.unit_price_incl)

    def test_zonder_btw_categorie_faalt(self) -> None:
        product = ensure_toeslagproduct(self.tenant)
        product.vat_category = None
        with self.assertRaises(ValidationError):
            price_toeslag_unit(product, self.price_category, Decimal("5.00"))


class ToeslagInstellingTests(MadeFlowTestCase):
    def test_none_zonder_account(self) -> None:
        self.assertIsNone(toeslag_instelling(None))

    def test_negatief_bedrag_is_geen_toeslag(self) -> None:
        account = CustomerAccount(small_order_threshold=15, small_order_fee=Decimal("-1"))
        self.assertIsNone(toeslag_instelling(account))


class ToeslagVoorWeergaveTests(_ToeslagBase):
    def test_incl_categorie_toont_het_ingestelde_bedrag(self) -> None:
        self.assertEqual(
            toeslag_voor_weergave(self.tenant, self.account, self.price_category),
            {"grens": 15, "bedrag": "5.00", "vat_rate": "9.00"},
        )

    def test_zonder_instelling_none(self) -> None:
        self.account.small_order_threshold = None
        self.assertIsNone(toeslag_voor_weergave(self.tenant, self.account, self.price_category))


class ToeslagTenantTests(_ToeslagBase, TwoTenantTestCase):
    def test_weergave_voor_andere_bakkerij_is_none(self) -> None:
        self.assertIsNone(toeslag_voor_weergave(self.other_tenant, self.account, None))

    def test_account_van_andere_bakkerij_faalt(self) -> None:
        order = self._bestel(20)
        vreemd = CustomerAccount.objects.create(
            user=User.objects.create_user(username="vreemd", password="x"),
            customer=self.other_customer,
            tenant=self.other_tenant,
            small_order_threshold=99,
            small_order_fee=Decimal("5.00"),
        )
        with self.assertRaises(ValueError):
            voeg_toeslag_toe(order, vreemd, self.price_category, bezorgen=True)
