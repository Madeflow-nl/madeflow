"""De pot-rij in de breakdown: welke bak, hoeveel kilo, en wat erin zit.

De teller zegt alleen "nog 3". De limieten-modal moet laten zien waarom, en de
kilo's van die bak kunnen bijzetten. Deze tests bewaken de payload die dat
voedt; het scherm zelf komt in een latere commit.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.utils import timezone

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, OrderLine
from production.models import StockProduction
from products.models import DoughPool, DoughPoolMember, DoughPoolOverride, Product
from products.services.availability import CapacityLayerInfo, get_capacity_breakdown
from products.services.dough_breakdown import pool_detail_from
from products.services.dough_layer import dough_pool_layer, pool_layer_with_detail
from products.services.dough_window import DoughWindow, window_for

WOENSDAG = date(2026, 4, 15)  # bakdag
DONDERDAG = date(2026, 4, 16)


def _dicht() -> dict[str, object]:
    return {"bakes": False, "kilos": "0", "serves": []}


def _schema(kilos: str, serves: list[int] | None = None) -> dict[str, object]:
    """Woensdag bakt voor woensdag en donderdag."""
    schema: dict[str, object] = {str(i): _dicht() for i in range(1, 8)}
    schema["3"] = {"bakes": True, "kilos": kilos, "serves": serves or [3, 4]}
    return schema


class _PotBreakdownBasis(MadeFlowTestCase):
    """Pot van 10 kg met broden van 1000 gram deeg."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=_schema("10.000")
        )
        self.brood = self._lid("Desembrood")

    def _lid(self, naam: str) -> Product:
        product = Product.objects.create(name=naam, tenant=self.tenant)
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=product,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000.00"),
        )
        return product

    def _verkoop(self, product: Product, aantal: int, dag: date = WOENSDAG) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            pickup_date=dag,
            fulfilment_type="pickup",
            status="processing",
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=aantal,
            unit_price=Decimal("1.00"),
            total_price=Decimal(aantal),
        )

    def _extra(self, product: Product, aantal: int, dag: date = WOENSDAG) -> None:
        StockProduction.objects.create(
            tenant=self.tenant, product=product, production_date=dag, quantity=aantal
        )

    def _pot_rij(
        self, product: Product | None = None, dag: date = WOENSDAG
    ) -> CapacityLayerInfo | None:
        breakdown = get_capacity_breakdown(product or self.brood, dag, self.tenant)
        return next((laag for laag in breakdown.layers if laag.kind == "pool"), None)


class PotRijInhoudTests(_PotBreakdownBasis):
    """De rij noemt de pot, de bak en de bron van de kilo's."""

    def test_pot_rij_noemt_pot_en_bak_uit_het_weekschema(self) -> None:
        rij = self._pot_rij()
        assert rij is not None
        detail = rij.pool
        assert detail is not None
        self.assertEqual(detail.pool_id, self.pool.pk)
        self.assertEqual(detail.pool_name, "Wit basisdeeg")
        self.assertEqual(len(detail.bakken), 1)
        bak = detail.bakken[0]
        self.assertEqual(bak.date, WOENSDAG)
        self.assertEqual(bak.kilos, Decimal("10.000"))
        self.assertFalse(bak.is_override)
        self.assertIsNone(bak.schedule_kilos)

    def test_uitzondering_toont_de_bron_en_het_weekschema_ernaast(self) -> None:
        DoughPoolOverride.objects.create(
            pool=self.pool, tenant=self.tenant, date=WOENSDAG, kilos=Decimal("4.000")
        )
        rij = self._pot_rij()
        assert rij is not None and rij.pool is not None
        bak = rij.pool.bakken[0]
        self.assertTrue(bak.is_override)
        self.assertEqual(bak.kilos, Decimal("4.000"))
        self.assertEqual(bak.schedule_kilos, Decimal("10.000"))

    def test_twee_bakken_voor_dezelfde_dag_geven_twee_rijen(self) -> None:
        """Een bijbak is een eigen bak met een eigen datum en eigen kilo's."""
        schema = _schema("10.000", serves=[3, 4])
        schema["4"] = {"bakes": True, "kilos": "5.000", "serves": [4]}
        self.pool.bake_schedule = schema
        self.pool.save(update_fields=["bake_schedule"])

        rij = self._pot_rij(dag=DONDERDAG)
        assert rij is not None and rij.pool is not None
        self.assertEqual(
            [(bak.date, bak.kilos) for bak in rij.pool.bakken],
            [(WOENSDAG, Decimal("10.000")), (DONDERDAG, Decimal("5.000"))],
        )


class PotRijVerbruikTests(_PotBreakdownBasis):
    """Besteld en extra staan apart, en de som klopt met de teller."""

    def test_besteld_en_extra_staan_apart(self) -> None:
        self._verkoop(self.brood, 3)
        self._extra(self.brood, 2)
        rij = self._pot_rij()
        assert rij is not None
        detail = rij.pool
        assert detail is not None
        self.assertEqual(detail.ordered_kilos, Decimal("3.000"))
        self.assertEqual(detail.extra_kilos, Decimal("2.000"))
        self.assertEqual(detail.free_kilos, Decimal("5.000"))

    def test_het_verbruik_is_van_de_hele_pot_niet_van_een_product(self) -> None:
        """De kilo's zijn van de bak; wat een buurman opeet telt gewoon mee."""
        pistolet = self._lid("Pistolet")
        self._verkoop(self.brood, 2)
        self._verkoop(pistolet, 4)
        rij = self._pot_rij()
        assert rij is not None and rij.pool is not None
        self.assertEqual(rij.pool.ordered_kilos, Decimal("6.000"))
        self.assertEqual(rij.pool.free_kilos, Decimal("4.000"))

    def test_de_som_sluit_aan_op_de_teller(self) -> None:
        self._verkoop(self.brood, 3)
        self._extra(self.brood, 2)
        rij = self._pot_rij()
        assert rij is not None
        detail = rij.pool
        assert detail is not None
        self.assertEqual(
            detail.ordered_kilos + detail.extra_kilos + detail.free_kilos, Decimal("10.000")
        )

    def test_overvolle_pot_geeft_geen_negatieve_vrije_ruimte(self) -> None:
        self._verkoop(self.brood, 12)
        rij = self._pot_rij()
        assert rij is not None and rij.pool is not None
        self.assertEqual(rij.pool.free_kilos, Decimal("0.000"))


class PotRijKilosPerStukTests(_PotBreakdownBasis):
    """Kilo's per stuk zijn van DIT brood, niet het gemiddelde van de pot.

    De modal rekent de vrije kilo's om naar stuks. Deelde hij het verbruik van
    de hele pot door de stuks van een product, dan telde een pot met een licht
    en een zwaar brood veel te weinig stuks (63,2 kg / 15 stuks gaf 3 waar 19
    paste).
    """

    def _licht_lid(self, naam: str, gram: str) -> Product:
        product = Product.objects.create(name=naam, tenant=self.tenant)
        DoughPoolMember.objects.create(
            pool=self.pool, product=product, tenant=self.tenant, manual_dough_grams=Decimal(gram)
        )
        return product

    def test_kilos_per_stuk_komt_van_het_geopende_brood(self) -> None:
        pistolet = self._licht_lid("Testbolletje", "250.00")
        self._verkoop(self.brood, 2)
        self._verkoop(pistolet, 8)
        rij = self._pot_rij(pistolet)
        assert rij is not None and rij.pool is not None
        self.assertEqual(rij.pool.kilos_per_piece, Decimal("0.250"))
        rij = self._pot_rij(self.brood)
        assert rij is not None and rij.pool is not None
        self.assertEqual(rij.pool.kilos_per_piece, Decimal("1.000"))

    def test_vrije_kilos_gedeeld_door_kilos_per_stuk_is_wat_de_teller_zegt(self) -> None:
        pistolet = self._licht_lid("Testbolletje", "250.00")
        self._verkoop(self.brood, 5)
        self._verkoop(pistolet, 4)
        rij = self._pot_rij(pistolet)
        assert rij is not None and rij.pool is not None
        assert rij.pool.kilos_per_piece is not None
        stuks = int(rij.pool.free_kilos / rij.pool.kilos_per_piece)
        self.assertEqual(stuks, rij.available)
        self.assertEqual(stuks, 16)

    def test_zonder_gewicht_geen_kilos_per_stuk(self) -> None:
        detail = pool_detail_from(
            window_for(self.pool, WOENSDAG),  # type: ignore[arg-type]
            "Wit basisdeeg",
            verbruikte_grammen=Decimal(0),
            extra_grammen=Decimal(0),
            vrije_grammen=Decimal("10000"),
            gram_per_stuk=Decimal(0),
        )
        self.assertIsNone(detail.kilos_per_piece)


class PotRijAfwezigTests(_PotBreakdownBasis):
    """Geen pot, geen rij: de andere lagen dragen geen pot-detail."""

    def test_product_zonder_pot_heeft_geen_pot_rij(self) -> None:
        los = Product.objects.create(name="Taart", tenant=self.tenant, daily_capacity=5)
        breakdown = get_capacity_breakdown(los, WOENSDAG, self.tenant)
        self.assertIsNone(next((laag for laag in breakdown.layers if laag.kind == "pool"), None))
        self.assertTrue(all(laag.pool is None for laag in breakdown.layers))

    def test_onweegbaar_lid_krijgt_geen_pot_rij(self) -> None:
        """Geen gewicht is een inrichtingsfout, geen pot-rij met nul kilo."""
        naamloos = Product.objects.create(name="Taart", tenant=self.tenant)
        DoughPoolMember.objects.create(pool=self.pool, product=naamloos, tenant=self.tenant)
        self.assertIsNone(self._pot_rij(naamloos))

    def test_dag_zonder_bak_krijgt_geen_pot_rij(self) -> None:
        self.assertIsNone(self._pot_rij(dag=date(2026, 4, 18)))


class PotRijQueryBudgetTests(_PotBreakdownBasis):
    """Het detail komt uit dezelfde berekening als de laag, dus zonder extra query."""

    def test_het_pot_detail_kost_geen_extra_query(self) -> None:
        self._verkoop(self.brood, 3)
        cache.clear()
        # Vijftien queries voor het hele breakdown-pad met pot: de dag-, week- en
        # periode-tellingen (dag en week elk met de extra uit de matrix erbij) plus
        # de pot-laag (lidmaatschap, venster, leden, bestellingen, extra-rijen) en
        # de voorraad-laag. Tot 10 dec 2026 achttien: de verdeling over de vakken
        # haalde sluitingen en historie op, maar het vak begrenst niet meer. Het
        # pot-DETAIL kost er geen: het komt uit dezelfde berekening als de laag,
        # wat de test hieronder vastlegt.
        with self.assertNumQueries(15):
            get_capacity_breakdown(self.brood, WOENSDAG, self.tenant)

    def test_de_laag_alleen_kost_evenveel_als_de_laag_met_detail(self) -> None:
        """Het bewijs dat het detail meelift: dezelfde queries, twee uitkomsten."""
        self._verkoop(self.brood, 3)
        cache.clear()
        with self.assertNumQueries(6):
            dough_pool_layer(self.brood, WOENSDAG, self.tenant)
        cache.clear()
        with self.assertNumQueries(6):
            pool_layer_with_detail(self.brood, WOENSDAG, self.tenant)


class PotRijTenantTests(TwoTenantTestCase):
    """De pot van een andere bakkerij komt nooit in de payload."""

    def test_pot_van_een_andere_bakkerij_geeft_geen_rij(self) -> None:
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.other_tenant.dough_pool_enabled = True
        self.other_tenant.save(update_fields=["dough_pool_enabled"])
        pool = DoughPool.objects.create(
            name="Vreemd deeg", tenant=self.other_tenant, bake_schedule=_schema("10.000")
        )
        brood = Product.objects.create(name="Desembrood", tenant=self.tenant)
        DoughPoolMember.objects.create(
            pool=pool,
            product=brood,
            tenant=self.other_tenant,
            manual_dough_grams=Decimal("1000.00"),
        )

        breakdown = get_capacity_breakdown(brood, WOENSDAG, self.tenant)
        self.assertIsNone(next((laag for laag in breakdown.layers if laag.kind == "pool"), None))


class PoolDetailFromTests(MadeFlowTestCase):
    """pool_detail_from splitst het totaal en verzint geen tweede telling."""

    def _venster(self) -> DoughWindow:
        pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=_schema("10.000")
        )
        venster = window_for(pool, WOENSDAG)
        assert venster is not None
        return venster

    def test_besteld_is_het_totaal_min_de_extra(self) -> None:
        detail = pool_detail_from(
            self._venster(),
            "Wit basisdeeg",
            verbruikte_grammen=Decimal("5000"),
            extra_grammen=Decimal("2000"),
            vrije_grammen=Decimal("5000"),
            gram_per_stuk=Decimal("1000"),
        )
        self.assertEqual(detail.ordered_kilos, Decimal("3.000"))
        self.assertEqual(detail.extra_kilos, Decimal("2.000"))
        self.assertEqual(detail.free_kilos, Decimal("5.000"))

    def test_negatieve_vrije_ruimte_wordt_nul(self) -> None:
        """Een overvolle bak toont nul vrij, geen min-getal."""
        detail = pool_detail_from(
            self._venster(),
            "Wit basisdeeg",
            verbruikte_grammen=Decimal("12000"),
            extra_grammen=Decimal(0),
            vrije_grammen=Decimal("-2000"),
            gram_per_stuk=Decimal("1000"),
        )
        self.assertEqual(detail.free_kilos, Decimal("0.000"))
        self.assertEqual(detail.ordered_kilos, Decimal("12.000"))
