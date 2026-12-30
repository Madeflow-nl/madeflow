"""create_order bij post zonder klantdag: de server zet de verzenddag.

Bevroren op woensdag 6 mei 2026 12:00; bestelgrens 18:00, 1 dag vooraf, verzenddagen
ma t/m vr. Eerstvolgende verzenddag = donderdag 7 mei.
"""

from __future__ import annotations

from datetime import date, time, timedelta
from decimal import Decimal
from typing import Any

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, OrderCreatedVia
from orders.services.capacity_error import CapacityError
from orders.services.order_create import OrderLineInput, create_order
from products.models import Product, ProductPrice

DONDERDAG = date(2026, 5, 7)
ADRES = {
    "shipping_name": "Jan Jansen",
    "shipping_address_1": "Dorpsstraat 12",
    "shipping_postcode": "1234AB",
    "shipping_city": "Ergens",
    "shipping_country": "NL",
}


def _zet_post(tenant: Tenant) -> None:
    tenant.cutoff_time = time(18, 0)
    tenant.order_cutoff_days = 1
    tenant.production_lead_days = 0
    tenant.bezorgdag_kiezen = False
    tenant.verzenddagen = [1, 2, 3, 4, 5]
    tenant.save()


class _PostMixin:
    tenant: Tenant
    price_category: Any
    vat_laag: Any
    customer: Any

    def _product(self, naam: str = "Pasta", **velden: Any) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag, **velden
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("5.00")
        )
        return product

    def _verzendproduct(self) -> Product:
        return self._product("Verzendkosten", is_shipping_fee=True)

    def _bestel(self, product: Product, **extra: Any) -> Order:
        kwargs: dict[str, Any] = {
            "customer": self.customer,
            "lines": [OrderLineInput(product_id=product.pk, quantity=1)],
            "fulfilment_type": "delivery",
            "payment_method": "cod",
            "tenant": self.tenant,
            "shipping_address": ADRES,
            "created_via": OrderCreatedVia.WEBSHOP,
        }
        kwargs.update(extra)
        order, _token = create_order(**kwargs)
        return order


class OrderCreatePostTests(_PostMixin, FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        _zet_post(self.tenant)
        self._verzendproduct()

    def test_zonder_datum_krijgt_verzenddag(self) -> None:
        order = self._bestel(self._product())
        self.assertEqual(order.delivery_date, DONDERDAG)
        self.assertEqual(order.production_date, DONDERDAG)
        self.assertEqual(order.shipping_method, "pakket")
        self.assertIsNone(order.pickup_date)

    def test_production_date_volgt_lead_days(self) -> None:
        self.tenant.production_lead_days = 1
        self.tenant.save(update_fields=["production_lead_days"])
        order = self._bestel(self._product())
        self.assertEqual(order.production_date, DONDERDAG - timedelta(days=1))

    def test_meegestuurde_datum_genegeerd(self) -> None:
        order = self._bestel(self._product(), delivery_date=date(2027, 1, 1))
        self.assertEqual(order.delivery_date, DONDERDAG)

    def test_productdagen_tellen_niet(self) -> None:
        """Roggedesem alleen op zaterdag: gaat gewoon mee op de verzenddag."""
        order = self._bestel(self._product("Roggedesem", available_days=[6]))
        self.assertEqual(order.delivery_date, DONDERDAG)

    def test_levertijd_schuift_verzenddag(self) -> None:
        """Koffie op bestelling (7 dagen): alles wacht mee (besluit 1a)."""
        koffie = self._product("Koffie", min_order_cutoff_days=7)
        pasta = self._product()
        order = self._bestel(
            koffie,
            lines=[
                OrderLineInput(product_id=koffie.pk, quantity=1),
                OrderLineInput(product_id=pasta.pk, quantity=1),
            ],
        )
        self.assertEqual(order.delivery_date, date(2026, 5, 13))  # wo 6 + 7 = wo 13

    def test_capaciteit_telt_nog(self) -> None:
        product = self._product(daily_capacity=0)
        with self.assertRaises(CapacityError):
            self._bestel(product)

    def test_geen_verzenddag_nette_fout_geen_order(self) -> None:
        self.tenant.verzenddagen = []
        Tenant.objects.filter(pk=self.tenant.pk).update(verzenddagen=[])
        with self.assertRaisesMessage(ValueError, "geen verzenddag beschikbaar"):
            self._bestel(self._product())
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())

    def test_verzendregel_komt_erop(self) -> None:
        order = self._bestel(self._product())
        self.assertTrue(order.lines.filter(product__is_shipping_fee=True).exists())

    def test_adresdelen_door_vangnet(self) -> None:
        order = self._bestel(self._product())
        self.assertEqual(order.shipping_street, "Dorpsstraat")
        self.assertEqual(order.shipping_house_number, "12")

    def test_twijfeladres_zonder_delen_geweigerd(self) -> None:
        adres = {**ADRES, "shipping_address_1": "Dorpsstraat 12 achterom"}
        with self.assertRaisesMessage(ValueError, "Controleer je adres"):
            self._bestel(self._product(), shipping_address=adres)
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())

    def test_backoffice_houdt_eigen_datum(self) -> None:
        """Besluit 2a: alleen de webshop krijgt de automatische verzenddag."""
        dag = date(2026, 5, 20)
        order = self._bestel(self._product(), delivery_date=dag, created_via="")
        self.assertEqual(order.delivery_date, dag)
        self.assertEqual(order.shipping_method, "")

    def test_backoffice_zonder_datum_blijft_fout(self) -> None:
        with self.assertRaises(ValueError):
            self._bestel(self._product(), created_via="")

    def test_klant_die_dag_kiest_blijft_dag_kiezen(self) -> None:
        self.price_category.bezorgdag_kiezen = True
        self.price_category.save(update_fields=["bezorgdag_kiezen"])
        dag = date(2026, 5, 20)
        order = self._bestel(self._product(), delivery_date=dag)
        self.assertEqual(order.delivery_date, dag)
        self.assertEqual(order.shipping_method, "")


class OrderCreatePostTenantTests(_PostMixin, FrozenTimeMixin, TwoTenantTestCase):
    def test_categorie_andere_tenant_raakt_niets(self) -> None:
        self.other_price_category.bezorgdag_kiezen = False
        self.other_price_category.save(update_fields=["bezorgdag_kiezen"])
        self._verzendproduct()
        dag = date(2026, 5, 20)
        order = self._bestel(self._product(), delivery_date=dag)
        self.assertEqual(order.delivery_date, dag)
        self.assertEqual(order.shipping_method, "")


class VersBroodNietPerPostTests(_PostMixin, FrozenTimeMixin, MadeFlowTestCase):
    """Twee deuren, blok A: vers brood (``niet_per_post``) gaat nooit per post."""

    def setUp(self) -> None:
        super().setUp()
        _zet_post(self.tenant)
        self._verzendproduct()

    def test_postorder_met_brood_wordt_geweigerd(self) -> None:
        brood = self._product("Masteluin", niet_per_post=True)
        with self.assertRaisesMessage(ValueError, "Masteluin versturen we niet per post"):
            self._bestel(brood)
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())

    def test_postorder_zonder_brood_gaat_door(self) -> None:
        order = self._bestel(self._product("Roggemeel"))
        self.assertEqual(order.delivery_date, DONDERDAG)
