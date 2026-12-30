"""De extra uit de productiematrix telt mee in de dag-, week- en periodelimiet.

Een limiet = alles wat er gebakken wordt: daglimiet 40, besteld 32 en 10 extra
voor de winkel, dan kan de webshop niets meer verkopen. Achter
``Tenant.extra_telt_in_limiet`` (standaard aan); uit = het oude gedrag. Zie
``docs/features/productie-quickview.md``.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from orders.services.capacity import validate_capacity_delta
from production.models import StockProduction
from products.models import DailyCapacityOverride, PeriodCapacityLimit, Product
from products.services.availability import (
    CapacityLayerInfo,
    check_and_reserve,
    get_availability,
    get_bulk_availability,
    get_capacity_breakdown,
    get_effective_available,
)
from products.services.capacity_counting import (
    Geclaimd,
    geclaimd_in_range,
    geclaimd_split_on_override_days,
    get_ordered_quantity,
)

# FrozenTimeMixin: vandaag = wo 6 mei 2026. Deze week = ma 11 .. zo 17 mei.
WO = date(2026, 5, 13)
DO = date(2026, 5, 14)
DI = date(2026, 5, 12)


class _ExtraHelpers:
    """Bestellingen en extra's aanmaken voor ``self.tenant``."""

    tenant: Tenant
    customer: Customer

    def _bestel(self, product: Product, dag: date, aantal: int) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=dag,
            status="processing",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=aantal,
            unit_price=Decimal("1.00"),
            total_price=Decimal("1.00") * aantal,
            tax_rate=Decimal("0.09"),
            total_tax=Decimal("0.09") * aantal,
        )
        return order

    def _bulk(self, product: Product, dag: date) -> int | None:
        """Wat het bulk-pad (dag-API, webshop-catalogus) als ruimte geeft."""
        info = get_bulk_availability([product.pk], dag, self.tenant)[product.pk]
        return info.available if info else None

    def _extra(self, product: Product, matrixdag: date, aantal: int) -> None:
        StockProduction.objects.create(
            tenant=self.tenant, product=product, production_date=matrixdag, quantity=aantal
        )


class DagLimietMetExtraTests(_ExtraHelpers, FrozenTimeMixin, MadeFlowTestCase):
    """Daglimiet 40, besteld 32: de extra gaat af van de ruimte van de webshop."""

    def setUp(self) -> None:
        super().setUp()
        self.desem = Product.objects.create(name="Desem", tenant=self.tenant, daily_capacity=40)
        self._bestel(self.desem, WO, 32)

    def test_extra_10_maakt_de_ruimte_0_nooit_negatief(self) -> None:
        self._extra(self.desem, WO, 10)
        self.assertEqual(get_availability(self.desem, WO, self.tenant), 0)

    def test_extra_5_laat_3_over(self) -> None:
        self._extra(self.desem, WO, 5)
        self.assertEqual(get_availability(self.desem, WO, self.tenant), 3)

    def test_schakelaar_uit_geeft_het_oude_getal(self) -> None:
        self.tenant.extra_telt_in_limiet = False
        self.tenant.save(update_fields=["extra_telt_in_limiet"])
        self._extra(self.desem, WO, 10)
        self.assertEqual(get_availability(self.desem, WO, self.tenant), 8)
        self.assertEqual(self._bulk(self.desem, WO), 8)

    def test_extra_op_een_dag_uitzondering_telt_ook_in_de_daglaag(self) -> None:
        DailyCapacityOverride.objects.create(
            product=self.desem, date=WO, capacity=45, tenant=self.tenant
        )
        self._extra(self.desem, WO, 10)
        self.assertEqual(get_availability(self.desem, WO, self.tenant), 3)

    def test_enkel_bulk_en_reservering_geven_hetzelfde_getal(self) -> None:
        self._extra(self.desem, WO, 5)
        self.assertEqual(self._bulk(self.desem, WO), 3)
        self.assertEqual(get_effective_available(self.desem, WO, self.tenant), 3)
        self.assertEqual(check_and_reserve(self.desem, WO, self.tenant, 4), (False, 3))
        self.assertEqual(check_and_reserve(self.desem, WO, self.tenant, 3), (True, 3))

    def test_checkout_weigert_als_de_extra_alles_opmaakt(self) -> None:
        self._extra(self.desem, WO, 50)
        ok, beschikbaar = check_and_reserve(self.desem, WO, self.tenant, 1)
        self.assertFalse(ok)
        self.assertEqual(beschikbaar, 0)

    def test_extra_op_een_variant_telt_op_de_root(self) -> None:
        half = Product.objects.create(name="Desem half", tenant=self.tenant, parent=self.desem)
        self._extra(half, WO, 6)
        self.assertEqual(get_availability(self.desem, WO, self.tenant), 2)
        self.assertEqual(get_availability(half, WO, self.tenant), 2)
        self.assertEqual(self._bulk(half, WO), 2)

    def test_bewerken_van_een_toekomstige_order_ziet_de_extra(self) -> None:
        self._extra(self.desem, WO, 8)
        order = self._bestel(self.desem, WO, 0)
        with self.assertRaises(ValueError):
            validate_capacity_delta(order, [(self.desem.pk, 1)])


class LeverdagenTests(_ExtraHelpers, FrozenTimeMixin, MadeFlowTestCase):
    """Extra op matrixdag D telt op afhaaldag D + leverdagen."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.production_lead_days = 1
        self.tenant.save(update_fields=["production_lead_days"])
        self.desem = Product.objects.create(name="Desem", tenant=self.tenant, daily_capacity=40)
        self._bestel(self.desem, WO, 32)

    def test_extra_van_dinsdag_telt_op_afhaaldag_woensdag(self) -> None:
        self._extra(self.desem, DI, 10)
        self.assertEqual(get_availability(self.desem, WO, self.tenant), 0)
        self.assertEqual(self._bulk(self.desem, WO), 0)

    def test_extra_van_woensdag_telt_niet_op_woensdag(self) -> None:
        self._extra(self.desem, WO, 10)
        self.assertEqual(get_availability(self.desem, WO, self.tenant), 8)
        self.assertEqual(self._bulk(self.desem, WO), 8)


class WeekEnPeriodeTests(_ExtraHelpers, FrozenTimeMixin, MadeFlowTestCase):
    """Weeklimiet 200, 150 besteld + 30 extra: de webshop kan nog 20."""

    def setUp(self) -> None:
        super().setUp()
        self.desem = Product.objects.create(name="Desem", tenant=self.tenant)
        self._bestel(self.desem, WO, 150)
        self._extra(self.desem, DO, 30)

    def _beide_paden(self) -> tuple[int | None, int | None]:
        return get_availability(self.desem, WO, self.tenant), self._bulk(self.desem, WO)

    def test_week(self) -> None:
        self.desem.weekly_capacity = 200
        self.desem.save(update_fields=["weekly_capacity"])
        self.assertEqual(self._beide_paden(), (20, 20))

    def test_periode(self) -> None:
        PeriodCapacityLimit.objects.create(
            product=self.desem,
            start_date=DI,
            end_date=DO + timedelta(days=10),
            capacity=200,
            tenant=self.tenant,
        )
        self.assertEqual(self._beide_paden(), (20, 20))

    def test_extra_op_een_dag_uitzondering_telt_niet_in_de_weekpot(self) -> None:
        """Carve-out: die dag wordt al door zijn eigen dag-instelling begrensd."""
        self.desem.weekly_capacity = 200
        self.desem.save(update_fields=["weekly_capacity"])
        DailyCapacityOverride.objects.create(
            product=self.desem, date=DO, capacity=60, tenant=self.tenant
        )
        self.assertEqual(self._beide_paden(), (50, 50))

    def test_schakelaar_uit_geeft_het_oude_weekgetal(self) -> None:
        self.tenant.extra_telt_in_limiet = False
        self.tenant.save(update_fields=["extra_telt_in_limiet"])
        self.desem.weekly_capacity = 200
        self.desem.save(update_fields=["weekly_capacity"])
        self.assertEqual(self._beide_paden(), (50, 50))


class VoorraadMuurTests(_ExtraHelpers, FrozenTimeMixin, MadeFlowTestCase):
    """Plank-inleg van een voorraad-artikel is geen extra bak en telt niet als geclaimd."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])

    def test_extra_van_een_voorraad_artikel_telt_niet(self) -> None:
        mes = Product.objects.create(
            name="Broodmes", tenant=self.tenant, daily_capacity=40, houd_voorraad=True
        )
        self._extra(mes, WO, 10)
        self.assertEqual(get_ordered_quantity(mes, WO, self.tenant), 0)

    def test_ook_niet_via_een_variant_van_een_voorraad_artikel(self) -> None:
        mes = Product.objects.create(
            name="Broodmes", tenant=self.tenant, daily_capacity=40, houd_voorraad=True
        )
        groot = Product.objects.create(name="Broodmes groot", tenant=self.tenant, parent=mes)
        self._extra(groot, WO, 10)
        self.assertEqual(get_ordered_quantity(mes, WO, self.tenant), 0)

    def test_gewoon_product_telt_wel(self) -> None:
        brood = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=40)
        self._extra(brood, WO, 10)
        self.assertEqual(get_ordered_quantity(brood, WO, self.tenant), 10)


class VandaagPadTests(_ExtraHelpers, FrozenTimeMixin, MadeFlowTestCase):
    """Een order voor vandaag toetst de planning niet; de extra verandert daar niets aan."""

    def test_bewerken_op_vandaag_blijft_toegestaan(self) -> None:
        vandaag = timezone.localdate()
        brood = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=40)
        order = self._bestel(brood, vandaag, 30)
        self._extra(brood, vandaag, 40)
        validate_capacity_delta(order, [(brood.pk, 35)])


class ExtraTenantIsolatieTests(_ExtraHelpers, FrozenTimeMixin, TwoTenantTestCase):
    """De extra van een andere bakkerij raakt de ruimte van deze bakkerij niet."""

    def test_extra_van_een_andere_bakkerij_telt_niet(self) -> None:
        desem = Product.objects.create(name="Desem", tenant=self.tenant, daily_capacity=40)
        self._bestel(desem, WO, 32)
        StockProduction.objects.create(
            tenant=self.other_tenant, product=desem, production_date=WO, quantity=10
        )
        self.assertEqual(get_availability(desem, WO, self.tenant), 8)
        self.assertEqual(self._bulk(desem, WO), 8)


class BreakdownMetExtraTests(_ExtraHelpers, FrozenTimeMixin, MadeFlowTestCase):
    """De limieten-modal ziet per laag hoeveel van het geclaimde extra is."""

    def setUp(self) -> None:
        super().setUp()
        self.desem = Product.objects.create(
            name="Desem", tenant=self.tenant, daily_capacity=40, weekly_capacity=200
        )
        self._bestel(self.desem, WO, 32)
        self._extra(self.desem, WO, 10)
        self._extra(self.desem, DO, 5)

    def _laag(self, kind: str) -> CapacityLayerInfo:
        lagen = get_capacity_breakdown(self.desem, WO, self.tenant).layers
        return next(laag for laag in lagen if laag.kind == kind)

    def test_dag_laag_draagt_geclaimd_en_het_deel_extra(self) -> None:
        dag = self._laag("day_fixed")
        self.assertEqual((dag.ordered, dag.extra, dag.available), (42, 10, 0))

    def test_week_laag_telt_de_extra_van_de_hele_week(self) -> None:
        week = self._laag("week")
        self.assertEqual((week.ordered, week.extra, week.ordered_total), (47, 15, 47))

    def test_breakdown_geeft_hetzelfde_getal_als_de_webshop(self) -> None:
        breakdown = get_capacity_breakdown(self.desem, WO, self.tenant)
        self.assertEqual(
            breakdown.effective_available, get_availability(self.desem, WO, self.tenant)
        )

    def test_schakelaar_uit_extra_is_nul(self) -> None:
        self.tenant.extra_telt_in_limiet = False
        self.tenant.save(update_fields=["extra_telt_in_limiet"])
        dag = self._laag("day_fixed")
        self.assertEqual((dag.ordered, dag.extra, dag.available), (32, 0, 8))


class GeclaimdTellingTests(_ExtraHelpers, FrozenTimeMixin, MadeFlowTestCase):
    """Besteld en extra apart, met dezelfde carve-out als de som."""

    def setUp(self) -> None:
        super().setUp()
        self.desem = Product.objects.create(name="Desem", tenant=self.tenant)
        self._bestel(self.desem, WO, 7)
        self._bestel(self.desem, DO, 3)
        self._extra(self.desem, WO, 4)
        self._extra(self.desem, DO, 2)

    def test_in_range(self) -> None:
        self.assertEqual(
            geclaimd_in_range(self.desem, WO, DO, self.tenant), Geclaimd(besteld=10, extra=6)
        )

    def test_split_streept_de_override_dag_in_beide_delen_weg(self) -> None:
        DailyCapacityOverride.objects.create(
            product=self.desem, date=DO, capacity=9, tenant=self.tenant
        )
        begrenzend, werkelijk = geclaimd_split_on_override_days(self.desem, DI, DO, self.tenant)
        self.assertEqual(begrenzend, Geclaimd(besteld=7, extra=4))
        self.assertEqual(werkelijk, Geclaimd(besteld=10, extra=6))
        self.assertEqual(werkelijk.totaal, 16)
