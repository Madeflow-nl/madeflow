"""Verzendquote en create_order rekenen dezelfde verzending (COMMIT_13a).

KRS-opzet: bezorgen 2,50, pakket 7,95, brievenbuspakje 3,95 (incl, btw laag),
drempel 75, brievenbuspakje aan (max 2000 g). Bevroren op woensdag 6 mei 2026.
"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal

from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, OrderCreatedVia
from orders.services.order_create import OrderLineInput, create_order
from orders.services.verzendquote import (
    post_verzendproduct,
    verzendproduct_voor_soort,
    verzendquote,
)
from pricing.utils import incl_to_excl
from products.models import Product, ProductPrice

ADRES = {
    "shipping_name": "Anne",
    "shipping_address_1": "Dorpsstraat 12",
    "shipping_postcode": "1234AB",
    "shipping_city": "Ergens",
}


class _Korenschoof(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        t = self.tenant
        t.cutoff_time, t.order_cutoff_days = time(18, 0), 1
        t.bezorgdag_kiezen, t.brievenbuspakje_aan, t.brievenbus_max_gram = False, True, 2000
        t.free_shipping_threshold = Decimal("75")
        t.save()
        self.bezorgen = self._verzend("bezorgen", "2.50")
        self.pakket = self._verzend("pakket", "7.95")
        self.brief = self._verzend("brievenbuspakje", "3.95")
        self.koffie = self._product("Koffie", "10.75", per_pakje=2, gram=250)
        self.meel = self._product("Meel 1 kg", "4.95", per_pakje=None, gram=1000)

    def _prijs(self, product: Product, incl: str) -> None:
        excl = incl_to_excl(Decimal(incl), self.vat_laag.rate)
        ProductPrice.objects.create(product=product, category=self.price_category, price=excl)

    def _verzend(self, soort: str, incl: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=soort.title(),
            sku=f"S-{soort}",
            is_active=True,
            is_shipping_fee=True,
            shipping_kind=soort,
            vat_category=self.vat_laag,
        )
        self._prijs(product, incl)
        return product

    def _product(self, naam: str, incl: str, per_pakje: int | None, gram: int) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=naam,
            is_active=True,
            vat_category=self.vat_laag,
            brievenbus_per_pakje=per_pakje,
            weight_grams=gram,
        )
        self._prijs(product, incl)
        return product

    def _quote(self, regels: list[tuple[Product, int]], fulfilment: str = "delivery"):  # type: ignore[no-untyped-def]
        return verzendquote(
            self.tenant, [(p.pk, n) for p, n in regels], self.price_category, None, fulfilment
        )

    def _order(self, regels: list[tuple[Product, int]]) -> Order:
        order, _t = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=p.pk, quantity=n) for p, n in regels],
            fulfilment_type="delivery",
            payment_method="cod",
            tenant=self.tenant,
            shipping_address=ADRES,
            created_via=OrderCreatedVia.WEBSHOP,
        )
        return order

    def _verzendbedrag(self, order: Order) -> Decimal | None:
        regel = order.lines.filter(product__is_shipping_fee=True).first()
        if regel is None:
            return None
        return (regel.total_price or Decimal("0")) + (regel.total_tax or Decimal("0"))


class VerzendquoteTests(_Korenschoof):
    def test_quote_brievenbuspakje_voor_twee_koffie(self) -> None:
        q = self._quote([(self.koffie, 2)])
        self.assertEqual(q.verzending.soort, "brievenbuspakje")
        self.assertEqual(q.prijs, Decimal("3.95"))
        self.assertEqual(q.nog_tot_gratis, Decimal("75") - Decimal("21.50"))

    def test_quote_pakket_met_meel_en_reden(self) -> None:
        q = self._quote([(self.koffie, 1), (self.meel, 1)])
        self.assertEqual(q.verzending.soort, "pakket")
        self.assertEqual(q.verzending.reden, "Met Meel 1 kg wordt het een pakket")
        self.assertEqual(q.prijs, Decimal("7.95"))

    def test_quote_gratis_boven_drempel(self) -> None:
        q = self._quote([(self.meel, 16)])
        self.assertTrue(q.verzending.gratis)
        self.assertIsNone(q.prijs)
        self.assertIsNone(q.nog_tot_gratis)

    def test_quote_ophalen_geen_verzending(self) -> None:
        q = self._quote([(self.meel, 2)], fulfilment="pickup")
        self.assertIsNone(q.verzending.soort)
        self.assertIsNone(q.prijs)

    def test_quote_valt_terug_op_pakket_zonder_brievenbusproduct(self) -> None:
        Product.objects.filter(pk=self.brief.pk).update(is_active=False)
        q = self._quote([(self.koffie, 2)])
        self.assertEqual(q.verzending.soort, "brievenbuspakje")
        self.assertEqual(q.prijs, Decimal("7.95"))
        self.assertEqual(verzendproduct_voor_soort(self.tenant, "brievenbuspakje"), self.pakket)

    def test_quote_zonder_pakketproduct_valt_terug_op_bezorgen(self) -> None:
        Product.objects.filter(pk__in=[self.brief.pk, self.pakket.pk]).update(is_active=False)
        q = self._quote([(self.meel, 1)])
        self.assertEqual(q.prijs, Decimal("2.50"))

    def test_quote_onbekend_of_verzendproduct_faalt(self) -> None:
        for pid in (999999, self.pakket.pk):
            with self.subTest(pid=pid), self.assertRaises(ValueError):
                verzendquote(self.tenant, [(pid, 1)], self.price_category, None, "delivery")
        with self.assertRaises(ValueError):
            verzendquote(self.tenant, [(self.koffie.pk, 0)], self.price_category, None, "delivery")

    def test_queries_vast_bij_meer_regels(self) -> None:
        weinig = [(self.koffie, 1)]
        veel = [(self._product(f"P{i}", "1.00", 6, 10), 1) for i in range(12)]
        # 5: producten, prijzen en ouder-prijzen (prefetch), verzendproduct, verzendprijs.
        # Vast, ongeacht het aantal regels.
        with self.assertNumQueries(5):
            self._quote(weinig)
        with self.assertNumQueries(5):
            self._quote(veel)


class CreateOrderPostSoortTests(_Korenschoof):
    def test_create_order_post_zet_soort_en_verzendregel(self) -> None:
        order = self._order([(self.koffie, 2)])
        self.assertEqual(order.shipping_method, "brievenbuspakje")
        self.assertEqual(self._verzendbedrag(order), Decimal("3.95"))
        self.assertEqual(order.delivery_date, date(2026, 5, 7))

    def test_create_order_en_quote_zelfde_bedrag(self) -> None:
        manden = [
            [(self.koffie, 2)],
            [(self.koffie, 3)],
            [(self.koffie, 1), (self.meel, 1)],
            [(self.meel, 16)],
            [(self.meel, 1)],
        ]
        for mand in manden:
            with self.subTest(mand=[(p.name, n) for p, n in mand]):
                q = self._quote(mand)
                order = self._order(mand)
                self.assertEqual(order.shipping_method, q.verzending.soort)
                self.assertEqual(self._verzendbedrag(order), q.prijs)

    def test_create_order_bezorgen_met_dag_ongewijzigd(self) -> None:
        self.price_category.bezorgdag_kiezen = True
        self.price_category.save(update_fields=["bezorgdag_kiezen"])
        order, _t = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.koffie.pk, quantity=2)],
            fulfilment_type="delivery",
            payment_method="cod",
            tenant=self.tenant,
            delivery_date=date(2026, 5, 8),
            shipping_address=ADRES,
            created_via=OrderCreatedVia.WEBSHOP,
        )
        self.assertEqual(order.shipping_method, "")
        self.assertEqual(self._verzendbedrag(order), Decimal("2.50"))

    def test_geen_verzendproduct_geen_halve_order(self) -> None:
        Product.objects.filter(is_shipping_fee=True).update(is_active=False)
        with self.assertRaises(ValueError):
            self._order([(self.meel, 1)])
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())


class PostVerzendproductTests(_Korenschoof):
    def test_kiest_uit_orderregels_en_zet_soort(self) -> None:
        from django.utils import timezone

        from orders.models import OrderLine

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="delivery",
            order_date=timezone.now(),
            total=Decimal("0"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.koffie,
            quantity=2,
            unit_price=Decimal("9.86"),
            total_price=Decimal("19.72"),
            total_tax=Decimal("1.78"),
        )
        self.assertEqual(post_verzendproduct(order, self.tenant, Decimal("75")), (self.brief, 1))
        order.refresh_from_db()
        self.assertEqual(order.shipping_method, "brievenbuspakje")
        self.assertEqual(post_verzendproduct(order, self.tenant, Decimal("10")), (None, 0))


class VerzendquoteTenantTests(FrozenTimeMixin, TwoTenantTestCase):
    def test_product_andere_tenant_faalt(self) -> None:
        vreemd = Product.objects.create(
            tenant=self.other_tenant,
            name="Vreemd",
            is_active=True,
            vat_category=self.other_vat_laag,
        )
        with self.assertRaises(ValueError):
            verzendquote(self.tenant, [(vreemd.pk, 1)], self.price_category, None, "delivery")
