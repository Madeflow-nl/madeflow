"""Regels voor boekingen: ``boeking_mengfout``, ``boeking_betaalfout`` en
``volle_boekingsdagen`` (docs/features/boeking-product.md)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from orders.services.boeking import (
    BOEKING_LOS_MELDING,
    BOEKING_VOORAF_MELDING,
    VOLLE_DAGEN_MAX,
    boeking_betaalfout,
    boeking_mengfout,
    volle_boekingsdagen,
)
from orders.services.order_create import OrderLineInput, create_order
from products.models import PriceCategory, Product, ProductPrice


class BoekingMengfoutTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.workshop = Product.objects.create(
            tenant=self.tenant, name="Workshop", is_active=True, is_boeking=True
        )
        self.proeverij = Product.objects.create(
            tenant=self.tenant, name="Proeverij", is_active=True, is_boeking=True
        )
        self.brood = Product.objects.create(tenant=self.tenant, name="Brood", is_active=True)
        self.krent = Product.objects.create(tenant=self.tenant, name="Krent", is_active=True)

    def test_alleen_een_boeking_mag(self) -> None:
        self.assertIsNone(boeking_mengfout(self.tenant, [self.workshop.pk]))

    def test_gewone_producten_samen_mag(self) -> None:
        self.assertIsNone(boeking_mengfout(self.tenant, [self.brood.pk, self.krent.pk]))

    def test_boeking_met_brood_geweigerd(self) -> None:
        self.assertEqual(
            boeking_mengfout(self.tenant, [self.workshop.pk, self.brood.pk]), BOEKING_LOS_MELDING
        )

    def test_twee_boekingen_geweigerd(self) -> None:
        self.assertEqual(
            boeking_mengfout(self.tenant, [self.workshop.pk, self.proeverij.pk]),
            BOEKING_LOS_MELDING,
        )

    def test_zelfde_boeking_op_twee_regels_geweigerd(self) -> None:
        self.assertEqual(
            boeking_mengfout(self.tenant, [self.workshop.pk, self.workshop.pk]),
            BOEKING_LOS_MELDING,
        )

    def test_variant_van_boeking_telt_als_boeking(self) -> None:
        variant = Product.objects.create(
            tenant=self.tenant, name="Workshop duo", is_active=True, parent=self.workshop
        )
        self.assertEqual(
            boeking_mengfout(self.tenant, [variant.pk, self.brood.pk]), BOEKING_LOS_MELDING
        )

    def test_boeking_van_andere_tenant_telt_niet(self) -> None:
        other = Tenant.objects.create(name="Andere", slug="andere-mengfout")
        vreemd = Product.objects.create(tenant=other, name="Vreemd", is_boeking=True)
        self.assertIsNone(boeking_mengfout(self.tenant, [vreemd.pk, self.brood.pk]))


class BoekingBetaalfoutTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.workshop = Product.objects.create(
            tenant=self.tenant, name="Workshop", is_active=True, is_boeking=True
        )
        self.brood = Product.objects.create(tenant=self.tenant, name="Brood", is_active=True)

    def test_mollie_en_bitcoin_mogen(self) -> None:
        for methode in ("mollie", "bitcoin"):
            self.assertIsNone(boeking_betaalfout(self.tenant, [self.workshop.pk], methode))

    def test_afhalen_en_op_rekening_geweigerd(self) -> None:
        for methode in ("cod", "on_account"):
            self.assertEqual(
                boeking_betaalfout(self.tenant, [self.workshop.pk], methode),
                BOEKING_VOORAF_MELDING,
            )

    def test_gewoon_product_mag_alles(self) -> None:
        for methode in ("cod", "on_account", "mollie"):
            self.assertIsNone(boeking_betaalfout(self.tenant, [self.brood.pk], methode))

    def test_variant_van_boeking_telt_als_boeking(self) -> None:
        variant = Product.objects.create(
            tenant=self.tenant, name="Workshop duo", is_active=True, parent=self.workshop
        )
        self.assertEqual(
            boeking_betaalfout(self.tenant, [variant.pk], "cod"), BOEKING_VOORAF_MELDING
        )

    def test_boeking_van_andere_tenant_telt_niet(self) -> None:
        other = Tenant.objects.create(name="Andere", slug="andere-betaalfout")
        vreemd = Product.objects.create(tenant=other, name="Vreemd", is_boeking=True)
        self.assertIsNone(boeking_betaalfout(self.tenant, [vreemd.pk], "cod"))


ZONDAG_X = date(2026, 10, 18)
ZONDAG_Y = date(2026, 10, 25)

# Gemeten plafond: queries die ``volle_boekingsdagen`` per kandidaat-dag doet voor
# een boeking met een dagcapaciteit. Groeit het, dan valt het hier op. Okt 2026:
# 5 -> 6, de dag-telling leest ook de extra uit de matrix (extra_telt_in_limiet).
QUERIES_PER_DAG = 6


class VolleBoekingsdagenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.workshop = Product.objects.create(
            tenant=self.tenant,
            name="Workshop",
            is_active=True,
            is_boeking=True,
            daily_capacity=1,
            vat_category=self.vat_laag,
        )

    def _boek(self, tenant: Tenant, product: Product, dag: date, status: str) -> None:
        klant = Customer.objects.create(
            tenant=tenant, name=f"Klant {dag} {status}", email=f"k{dag}{status}@example.com"
        )
        order = Order.objects.create(
            tenant=tenant,
            customer=klant,
            pickup_date=dag,
            status=status,
            order_date=timezone.now(),
            total=Decimal("95.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=Decimal("95.00"),
            total_price=Decimal("95.00"),
            total_tax=Decimal("7.84"),
            tax_rate=Decimal("0.0900"),
        )

    def test_geboekte_zondag_is_vol(self) -> None:
        self._boek(self.tenant, self.workshop, ZONDAG_X, "processing")
        self.assertEqual(
            volle_boekingsdagen([self.workshop], [ZONDAG_X, ZONDAG_Y], self.tenant), {ZONDAG_X}
        )

    def test_geannuleerde_boeking_telt_niet(self) -> None:
        self._boek(self.tenant, self.workshop, ZONDAG_X, "cancelled")
        self.assertEqual(volle_boekingsdagen([self.workshop], [ZONDAG_X], self.tenant), set())

    def test_variant_deelt_de_cap_van_de_parent(self) -> None:
        duo = Product.objects.create(
            tenant=self.tenant, name="Workshop duo", is_active=True, parent=self.workshop
        )
        self._boek(self.tenant, self.workshop, ZONDAG_X, "processing")
        self.assertEqual(volle_boekingsdagen([duo], [ZONDAG_X], self.tenant), {ZONDAG_X})

    def test_zonder_cap_nooit_vol(self) -> None:
        vrij = Product.objects.create(
            tenant=self.tenant, name="Rondleiding", is_active=True, is_boeking=True
        )
        self._boek(self.tenant, vrij, ZONDAG_X, "processing")
        self.assertEqual(volle_boekingsdagen([vrij], [ZONDAG_X], self.tenant), set())

    def test_zonder_producten_of_datums_geen_queries(self) -> None:
        with self.assertNumQueries(0):
            self.assertEqual(volle_boekingsdagen([], [ZONDAG_X], self.tenant), set())
            self.assertEqual(volle_boekingsdagen([self.workshop], [], self.tenant), set())

    def test_boeking_van_andere_tenant_maakt_de_dag_niet_vol(self) -> None:
        other = Tenant.objects.create(name="Andere", slug="andere-volle-dagen")
        PriceCategory.objects.create(tenant=other, name="Retail", slug="retail")
        self._boek(other, self.workshop, ZONDAG_X, "processing")
        self.assertEqual(volle_boekingsdagen([self.workshop], [ZONDAG_X], self.tenant), set())

    def test_query_plafond_per_kandidaat_dag(self) -> None:
        dagen = [ZONDAG_X, ZONDAG_Y, date(2026, 11, 1)]
        with CaptureQueriesContext(connection) as ctx:
            volle_boekingsdagen([self.workshop], dagen, self.tenant)
        self.assertLessEqual(len(ctx.captured_queries), QUERIES_PER_DAG * len(dagen))

    def test_volle_zondag_forceren_via_de_order_weigert_de_muur(self) -> None:
        """De kalender is weergave; ``create_order`` blijft de muur voor een volle dag."""
        ProductPrice.objects.create(
            product=self.workshop, category=self.price_category, price=Decimal("95.00")
        )
        locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self._boek(self.tenant, self.workshop, ZONDAG_X, "processing")
        with self.assertRaises(ValueError) as ctx:
            create_order(
                customer=self.customer,
                lines=[OrderLineInput(product_id=self.workshop.pk, quantity=1)],
                fulfilment_type="pickup",
                payment_method="mollie",
                pickup_date=ZONDAG_X,
                pickup_location=locatie,
                tenant=self.tenant,
            )
        self.assertIn("Workshop", str(ctx.exception))

    def test_alleen_de_eerste_kandidaat_dagen_worden_getoetst(self) -> None:
        """Query-budget: een boeking die elke dag kan, kost niet 90 keer de cap-motor."""
        dagen = [ZONDAG_X + timedelta(days=i) for i in range(VOLLE_DAGEN_MAX + 5)]
        voorbij = dagen[VOLLE_DAGEN_MAX]
        self._boek(self.tenant, self.workshop, voorbij, "processing")
        with CaptureQueriesContext(connection) as ctx:
            volle = volle_boekingsdagen([self.workshop], dagen, self.tenant)
        self.assertNotIn(voorbij, volle)
        self.assertLessEqual(len(ctx.captured_queries), QUERIES_PER_DAG * VOLLE_DAGEN_MAX)
