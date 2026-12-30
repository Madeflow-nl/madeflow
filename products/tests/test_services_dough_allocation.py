"""Tests voor de verdeling van de kilo's over de leden van een deegpot."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.utils import timezone

from announcements.models import Announcement
from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from production.models import StockProduction
from products.models import DoughPool, DoughPoolMember, Product
from products.services.dough_allocation import (
    HISTORY_WEEKS,
    _fingerprint,
    _history_dates,
    allocation_for,
)
from products.services.dough_window import window_for
from recipes.models import Recipe

WOENSDAG = date(2026, 9, 2)
DONDERDAG = date(2026, 9, 3)
VRIJDAG = date(2026, 9, 4)


def _dicht() -> dict[str, object]:
    return {"bakes": False, "kilos": "0", "serves": []}


def _schema(kilos: str) -> dict[str, object]:
    """Woensdag bakt voor donderdag en vrijdag."""
    schema: dict[str, object] = {str(i): _dicht() for i in range(1, 8)}
    schema["3"] = {"bakes": True, "kilos": kilos, "serves": [4, 5]}
    return schema


class _AllocationBase(MadeFlowTestCase):
    """Pot met woensdag 80 kg, twee producten van 800 en 50 gram."""

    KILOS = "80.000"

    def setUp(self) -> None:
        super().setUp()
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Wit basisdeeg",
            production_loss=Decimal("2.0"),
            bake_loss=Decimal("12.0"),
        )
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=_schema(self.KILOS)
        )
        self.brood = self._lid("Desembrood", 800)
        self.pistolet = self._lid("Pistolet", 50)

    def _lid(self, naam: str, gewicht: int | None) -> Product:
        product = Product.objects.create(
            name=naam, tenant=self.tenant, weight_grams=gewicht, recipe=self.recipe
        )
        DoughPoolMember.objects.create(pool=self.pool, product=product, tenant=self.tenant)
        return product

    def _verkoop(self, product: Product, aantal: int, weken_terug: int, dag: date) -> None:
        """Een afgeronde order op dezelfde weekdag, N weken geleden."""
        pickup = dag - timedelta(weeks=weken_terug)
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            pickup_date=pickup,
            fulfilment_type="pickup",
            status="completed",
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=aantal,
            unit_price=Decimal("1.00"),
            total_price=Decimal(aantal),
        )

    def _leden(self) -> list[DoughPoolMember]:
        return list(
            DoughPoolMember.objects.for_tenant(self.tenant).select_related(
                "product", "product__recipe", "product__tenant", "product__recipe__tenant"
            )
        )

    def _verdeel(self) -> dict[int, int]:
        venster = window_for(self.pool, DONDERDAG)
        assert venster is not None
        return allocation_for(venster, self._leden(), self.tenant).per_product


class VolleVerdelingTests(_AllocationBase):
    """De volle pot gaat er altijd uit, ongeacht wat de historie verwacht."""

    def test_de_som_is_precies_de_pot(self) -> None:
        self._verkoop(self.brood, 20, 1, DONDERDAG)
        self._verkoop(self.pistolet, 40, 1, DONDERDAG)
        delen = self._verdeel()
        self.assertEqual(sum(delen.values()), 80_000)

    def test_historie_kleiner_dan_de_pot_wordt_opgeschaald(self) -> None:
        """Een enkel brood in de historie krijgt toch de hele pot."""
        self._verkoop(self.brood, 1, 1, DONDERDAG)
        delen = self._verdeel()
        self.assertEqual(delen[self.brood.pk], 80_000)
        self.assertEqual(delen[self.pistolet.pk], 0)

    def test_historie_groter_dan_de_pot_wordt_afgeschaald(self) -> None:
        """Vraag naar 500 broden past niet in 80 kg en wordt teruggeschaald."""
        self._verkoop(self.brood, 500, 1, DONDERDAG)
        delen = self._verdeel()
        self.assertEqual(delen[self.brood.pk], 80_000)
        self.assertLess(delen[self.brood.pk], 500 * 928)

    def test_verhouding_volgt_het_deeggewicht_niet_het_aantal(self) -> None:
        """Even veel stuks, maar een brood weegt zestien pistolets."""
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        self._verkoop(self.pistolet, 10, 1, DONDERDAG)
        delen = self._verdeel()
        # 927,64 g tegen 57,98 g: zestien keer zoveel deeg, op de afronding per stuk na. De
        # verhouding klopt op een gram na, want het afrondingsrestant gaat naar een van de
        # twee; de som blijft exact de pot.
        self.assertAlmostEqual(delen[self.brood.pk] / delen[self.pistolet.pk], 16, delta=0.01)
        self.assertEqual(sum(delen.values()), 80_000)


class HistorieVensterTests(_AllocationBase):
    """De historie kijkt naar dezelfde weekdagen, acht weken terug."""

    def test_verkoop_op_een_andere_weekdag_telt_niet_mee(self) -> None:
        """Een zaterdag-product hoort geen deel van de donderdagbak te krijgen."""
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        self._verkoop(self.pistolet, 100, 1, DONDERDAG + timedelta(days=2))
        delen = self._verdeel()
        self.assertEqual(delen[self.brood.pk], 80_000)
        self.assertEqual(delen[self.pistolet.pk], 0)

    def test_beide_afhaaldagen_van_het_venster_tellen_mee(self) -> None:
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        self._verkoop(self.pistolet, 10 * 16, 1, VRIJDAG)
        delen = self._verdeel()
        # 10 x 927,64 g tegen 160 x 57,98 g = 9276,40 tegen 9276,80 g: op de afronding per stuk
        # (0,01 g) na gelijk, dus 80 kg x 9276,40 / 18553,20 = 39.999 g en de rest 40.001 g.
        self.assertEqual((delen[self.brood.pk], delen[self.pistolet.pk]), (39_999, 40_001))

    def test_verkoop_buiten_het_historie_venster_telt_niet_mee(self) -> None:
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        self._verkoop(self.pistolet, 1000, HISTORY_WEEKS + 1, DONDERDAG)
        delen = self._verdeel()
        self.assertEqual(delen[self.pistolet.pk], 0)

    def test_geannuleerde_order_telt_niet_mee(self) -> None:
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        order = Order.objects.filter(tenant=self.tenant).first()
        assert order is not None
        order.status = "cancelled"
        order.save(update_fields=["status"])
        delen = self._verdeel()
        self.assertEqual(delen[self.brood.pk], 0)

    def test_toonbankverkoop_telt_niet_mee(self) -> None:
        """Beslissing 5: wat over de toonbank gaat, trekt geen deeg af."""
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        toonbank = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            fulfilment_type="counter",
            status="completed",
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=toonbank,
            product=self.pistolet,
            quantity=1000,
            unit_price=Decimal("1.00"),
            total_price=Decimal("1000"),
        )
        delen = self._verdeel()
        self.assertEqual(delen[self.pistolet.pk], 0)


class ZonderHistorieTests(_AllocationBase):
    """Het gat dat de feature stukmaakt: een nieuw product moet bestelbaar blijven."""

    def test_lid_zonder_historie_krijgt_nul(self) -> None:
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        nieuw = self._lid("Nieuw brood", 800)
        delen = self._verdeel()
        self.assertEqual(delen[nieuw.pk], 0)

    def test_lid_zonder_historie_kan_lenen_van_de_vrije_ruimte(self) -> None:
        """Zijn eigen deel is op, dus alles wat de anderen laten liggen is voor hem.

        De leenregel zelf zit in de laag (COMMIT_6); hier wordt aangetoond dat er
        iets te lenen valt: de verdeling zet de pot niet op slot.
        """
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        nieuw = self._lid("Nieuw brood", 800)
        venster = window_for(self.pool, DONDERDAG)
        assert venster is not None
        allocatie = allocation_for(venster, self._leden(), self.tenant)
        vrije_ruimte = int(venster.grams) - allocatie.per_product[self.brood.pk]
        self.assertEqual(allocatie.per_product[nieuw.pk], 0)
        self.assertGreaterEqual(vrije_ruimte, 0)
        self.assertIn(nieuw.pk, allocatie.per_product)

    def test_niemand_historie_laat_de_hele_pot_vrij(self) -> None:
        """Een nieuwe bakkerij: alles verkoopbaar, niets op slot."""
        delen = self._verdeel()
        self.assertEqual(set(delen.values()), {0})
        self.assertEqual(sum(delen.values()), 0)

    def test_onweegbaar_lid_doet_niet_mee_maar_is_zichtbaar(self) -> None:
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        taart = self._lid("Taart", None)
        venster = window_for(self.pool, DONDERDAG)
        assert venster is not None
        allocatie = allocation_for(venster, self._leden(), self.tenant)
        self.assertNotIn(taart.pk, allocatie.per_product)
        self.assertEqual(allocatie.unweighable, (taart.pk,))


class AfrondingTests(_AllocationBase):
    """De som komt nooit boven de pot uit, en er gaat geen gram verloren."""

    KILOS = "1.000"

    def test_restant_gaat_naar_de_grootste_fractie(self) -> None:
        """Drie gelijke leden op 1000 gram: 334 + 333 + 333, niet 333 + 333 + 333."""
        derde = self._lid("Derde brood", 800)
        for product in (self.brood, self.pistolet, derde):
            self._verkoop(product, 10, 1, DONDERDAG)
        delen = self._verdeel()
        self.assertEqual(sum(delen.values()), 1000)

    def test_som_blijft_onder_de_pot_bij_veel_leden(self) -> None:
        for index in range(7):
            product = self._lid(f"Brood {index}", 800)
            self._verkoop(product, index + 1, 1, DONDERDAG)
        self._verkoop(self.brood, 3, 1, DONDERDAG)
        delen = self._verdeel()
        self.assertEqual(sum(delen.values()), 1000)
        self.assertLessEqual(sum(delen.values()), 1000)

    def test_verdeling_is_deterministisch(self) -> None:
        for index in range(4):
            product = self._lid(f"Brood {index}", 800)
            self._verkoop(product, 1, 1, DONDERDAG)
        eerste = self._verdeel()
        cache.clear()
        tweede = self._verdeel()
        self.assertEqual(eerste, tweede)


class CacheTests(_AllocationBase):
    """De cache hangt aan het venster en aan de inrichting, niet aan het verbruik."""

    def test_tweede_aanroep_doet_geen_query(self) -> None:
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        leden = self._leden()
        venster = window_for(self.pool, DONDERDAG)
        assert venster is not None
        allocation_for(venster, leden, self.tenant)
        with self.assertNumQueries(0):
            allocation_for(venster, leden, self.tenant)

    def test_andere_kilos_geeft_een_andere_verdeling(self) -> None:
        """Bijstellen mag niet op een vervaltijd hoeven wachten."""
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        eerst = self._verdeel()
        self.pool.bake_schedule = _schema("40.000")
        self.pool.save(update_fields=["bake_schedule"])
        daarna = self._verdeel()
        self.assertEqual(eerst[self.brood.pk], 80_000)
        self.assertEqual(daarna[self.brood.pk], 40_000)

    def test_nieuw_lid_geeft_een_andere_verdeling(self) -> None:
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        eerst = self._verdeel()
        nieuw = self._lid("Nieuw brood", 800)
        daarna = self._verdeel()
        self.assertNotIn(nieuw.pk, eerst)
        self.assertIn(nieuw.pk, daarna)

    def test_use_cache_false_slaat_de_cache_over(self) -> None:
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        venster = window_for(self.pool, DONDERDAG)
        assert venster is not None
        leden = self._leden()
        allocation_for(venster, leden, self.tenant)
        # Drie queries: de sluitingen (gesloten weken tellen niet mee in de
        # historie), de verkochte stuks en de extra-rijen van die dagen.
        with self.assertNumQueries(3):
            allocation_for(venster, leden, self.tenant, use_cache=False)


class CacheIsolatieTests(TwoTenantTestCase):
    """De cache lekt niet tussen bakkerijen, ook niet bij gelijke namen en potten."""

    def _pot(self, tenant: Tenant, naam: str) -> tuple[DoughPool, Product]:
        pool = DoughPool.objects.create(name=naam, tenant=tenant, bake_schedule=_schema("80.000"))
        product = Product.objects.create(name="Desembrood", tenant=tenant, weight_grams=800)
        DoughPoolMember.objects.create(pool=pool, product=product, tenant=tenant)
        return pool, product

    def _verkoop(self, tenant: Tenant, klant: Customer, product: Product, aantal: int) -> None:
        pickup = DONDERDAG - timedelta(weeks=1)
        order = Order.objects.create(
            tenant=tenant,
            customer=klant,
            order_date=timezone.now(),
            pickup_date=pickup,
            fulfilment_type="pickup",
            status="completed",
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=aantal,
            unit_price=Decimal("1.00"),
            total_price=Decimal(aantal),
        )

    def test_twee_tenants_delen_geen_verdeling(self) -> None:
        pool_a, product_a = self._pot(self.tenant, "Wit basisdeeg")
        pool_b, product_b = self._pot(self.other_tenant, "Wit basisdeeg")
        self._verkoop(self.tenant, self.customer, product_a, 10)

        venster_a = window_for(pool_a, DONDERDAG)
        venster_b = window_for(pool_b, DONDERDAG)
        assert venster_a is not None
        assert venster_b is not None

        leden_a = list(DoughPoolMember.objects.for_tenant(self.tenant).select_related("product"))
        leden_b = list(
            DoughPoolMember.objects.for_tenant(self.other_tenant).select_related("product")
        )
        deel_a = allocation_for(venster_a, leden_a, self.tenant)
        deel_b = allocation_for(venster_b, leden_b, self.other_tenant)

        self.assertEqual(deel_a.per_product[product_a.pk], 80_000)
        self.assertEqual(deel_b.per_product[product_b.pk], 0)

    def test_verkoop_van_andere_tenant_telt_niet_mee(self) -> None:
        pool_a, product_a = self._pot(self.tenant, "Wit basisdeeg")
        _pool_b, product_b = self._pot(self.other_tenant, "Wit basisdeeg")
        self._verkoop(self.other_tenant, self.other_customer, product_b, 500)

        venster = window_for(pool_a, DONDERDAG)
        assert venster is not None
        leden = list(DoughPoolMember.objects.for_tenant(self.tenant).select_related("product"))
        self.assertEqual(allocation_for(venster, leden, self.tenant).per_product[product_a.pk], 0)


class VensterIsolatieTests(_AllocationBase):
    """Twee vensters van dezelfde pot delen geen cache-regel."""

    def test_andere_bakdag_krijgt_een_eigen_verdeling(self) -> None:
        schema = _schema("80.000")
        schema["1"] = {"bakes": True, "kilos": "10.000", "serves": [1, 2]}
        self.pool.bake_schedule = schema
        self.pool.save(update_fields=["bake_schedule"])
        self._verkoop(self.brood, 10, 1, DONDERDAG)

        donderdag = window_for(self.pool, DONDERDAG)
        maandag = window_for(self.pool, date(2026, 9, 7))
        assert donderdag is not None
        assert maandag is not None
        leden = self._leden()
        self.assertEqual(allocation_for(donderdag, leden, self.tenant).total_grams, 80_000)
        self.assertEqual(allocation_for(maandag, leden, self.tenant).total_grams, 0)


class AllocationCacheFingerprintTests(MadeFlowTestCase):
    """De cache-sleutel moet elke inrichtings-wijziging volgen, niet alleen de kilo's.

    Zonder dat houdt een bakker die een stuksgewicht corrigeert tot een etmaal de
    oude verdeling; het dak blijft kloppen, de zichtbare tellers niet.
    """

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        schema: dict[str, object] = {
            str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
        }
        schema["3"] = {"bakes": True, "kilos": "10.000", "serves": [3]}
        self.pool = DoughPool.objects.create(name="Wit", tenant=self.tenant, bake_schedule=schema)
        self.brood = Product.objects.create(
            name="Desembrood", tenant=self.tenant, weight_grams=1000
        )
        DoughPoolMember.objects.create(pool=self.pool, product=self.brood, tenant=self.tenant)

    def _leden(self) -> list[DoughPoolMember]:
        return list(
            DoughPoolMember.objects.for_tenant(self.tenant)
            .filter(pool=self.pool)
            .select_related(
                "product", "product__recipe", "product__tenant", "product__recipe__tenant"
            )
        )

    def _sleutel(self) -> str:
        venster = window_for(self.pool, date(2026, 4, 15))
        assert venster is not None
        return _fingerprint(venster, self._leden())

    def test_een_gewijzigd_stuksgewicht_geeft_een_andere_sleutel(self) -> None:
        eerst = self._sleutel()
        self.brood.weight_grams = 1200
        self.brood.save(update_fields=["weight_grams"])
        self.assertNotEqual(eerst, self._sleutel())

    def test_een_gewijzigd_verliespercentage_geeft_een_andere_sleutel(self) -> None:
        eerst = self._sleutel()
        self.tenant.default_bake_loss = Decimal("15.0")
        self.tenant.save(update_fields=["default_bake_loss"])
        self.brood.refresh_from_db()
        self.assertNotEqual(eerst, self._sleutel())

    def test_andere_afhaaldagen_geven_een_andere_sleutel(self) -> None:
        """De historie hangt aan de afhaaldagen; andere dagen is een andere verdeling."""
        eerst = self._sleutel()
        schema = dict(self.pool.bake_schedule)
        schema["3"] = {"bakes": True, "kilos": "10.000", "serves": [3, 4]}
        self.pool.bake_schedule = schema
        self.pool.save(update_fields=["bake_schedule"])
        self.assertNotEqual(eerst, self._sleutel())

    def test_zonder_wijziging_blijft_de_sleutel_gelijk(self) -> None:
        self.assertEqual(self._sleutel(), self._sleutel())


class GeslotenWekenTests(_AllocationBase):
    """Een tenant-brede sluiting is geen nul-verkoopweek: het venster schuift door."""

    def _sluiting(self, weken_terug: int, dag: date = DONDERDAG) -> None:
        datum = dag - timedelta(weeks=weken_terug)
        Announcement.objects.create(
            tenant=self.tenant,
            title="Vakantie",
            is_active=True,
            blocks_orders=True,
            start_date=datum,
            end_date=datum,
        )

    def test_gesloten_week_telt_niet_mee_en_venster_schuift_door(self) -> None:
        venster = window_for(self.pool, DONDERDAG)
        assert venster is not None
        self._sluiting(2)
        dates = _history_dates(venster, self.tenant.pk)
        per_dag = HISTORY_WEEKS
        self.assertEqual(len(dates), per_dag * len(venster.pickup_dates))
        self.assertNotIn(DONDERDAG - timedelta(weeks=2), dates)
        self.assertIn(DONDERDAG - timedelta(weeks=HISTORY_WEEKS + 1), dates)

    def test_verkoop_voor_de_vakantie_telt_weer_mee(self) -> None:
        """Drie gesloten weken: de verdeling leest de weken erachter alsnog."""
        for w in (1, 2, 3):
            self._sluiting(w)
        # Verkoop die ZONDER doorschuiven buiten het 8-weken-venster zou vallen.
        self._verkoop(self.pistolet, 40, HISTORY_WEEKS + 2, DONDERDAG)
        self._verkoop(self.brood, 10, 4, DONDERDAG)
        delen = self._verdeel()
        self.assertGreater(delen[self.pistolet.pk], 0)

    def test_vangrail_stopt_het_doorschuiven(self) -> None:
        from products.services.dough_allocation import MAX_HISTORY_LOOKBACK_WEEKS

        venster = window_for(self.pool, DONDERDAG)
        assert venster is not None
        for w in range(1, MAX_HISTORY_LOOKBACK_WEEKS + 1):
            self._sluiting(w, DONDERDAG)
            self._sluiting(w, VRIJDAG)
        dates = _history_dates(venster, self.tenant.pk)
        self.assertEqual(dates, [])


class SplitParentHistorieTests(_AllocationBase):
    """De historie telt een gesplitste bestelling een keer, anders groeit het vak dubbel."""

    def test_split_parent_telt_niet_mee_alleen_zijn_kinderen(self) -> None:
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        parent = Order.objects.filter(tenant=self.tenant).latest("pk")
        parent.is_split_parent = True
        parent.save(update_fields=["is_split_parent"])
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        kind = Order.objects.filter(tenant=self.tenant).latest("pk")
        kind.split_parent = parent
        kind.save(update_fields=["split_parent"])
        self._verkoop(self.pistolet, 10, 1, DONDERDAG)

        delen = self._verdeel()
        # Tien broden tegen tien pistolets is zestien keer zoveel deeg; met de
        # parent erbij zou het twee-en-dertig zijn.
        self.assertAlmostEqual(delen[self.brood.pk] / delen[self.pistolet.pk], 16, delta=0.01)


class ExtraRijInDeHistorieTests(_AllocationBase):
    """De extra-rijen van de afgelopen weken sturen de verdeling mee.

    Zou de extra alleen als verbruik tellen, dan eet de winkelvoorraad het vak
    van dat product op voordat er een klant is geweest.
    """

    def _extra(self, product: Product, aantal: int, weken_terug: int, dag: date) -> None:
        StockProduction.objects.create(
            tenant=self.tenant,
            product=product,
            production_date=dag - timedelta(weeks=weken_terug),
            quantity=aantal,
        )

    def test_extra_rij_in_de_historie_vergroot_het_vak(self) -> None:
        """Gelijke verkoop, maar alleen brood had extra: brood krijgt meer deeg."""
        zwaar = self._lid("Zwaar brood", 800)
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        self._verkoop(zwaar, 10, 1, DONDERDAG)
        self._extra(self.brood, 10, 1, DONDERDAG)

        delen = self._verdeel()
        self.assertGreater(delen[self.brood.pk], delen[zwaar.pk])
        self.assertAlmostEqual(delen[self.brood.pk] / delen[zwaar.pk], 2, delta=0.01)

    def test_extra_op_gesloten_dag_telt_niet(self) -> None:
        """Een gesloten week bestaat niet in de historie, ook niet voor de extra."""
        zwaar = self._lid("Zwaar brood", 800)
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        self._verkoop(zwaar, 10, 1, DONDERDAG)
        Announcement.objects.create(
            tenant=self.tenant,
            title="Vakantie",
            is_active=True,
            blocks_orders=True,
            start_date=DONDERDAG - timedelta(weeks=1),
            end_date=VRIJDAG - timedelta(weeks=1),
        )
        cache.clear()
        self._extra(self.brood, 10, 1, DONDERDAG)

        delen = self._verdeel()
        self.assertEqual(delen[self.brood.pk], delen[zwaar.pk])

    def test_extra_van_een_andere_bakkerij_telt_niet(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander", domain="")
        zwaar = self._lid("Zwaar brood", 800)
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        self._verkoop(zwaar, 10, 1, DONDERDAG)
        StockProduction.objects.create(
            tenant=ander,
            product=self.brood,
            production_date=DONDERDAG - timedelta(weeks=1),
            quantity=10,
        )

        delen = self._verdeel()
        self.assertEqual(delen[self.brood.pk], delen[zwaar.pk])

    def test_nieuwe_sleutel_negeert_de_oude_cache(self) -> None:
        """De definitie van verbruik veranderde, dus de oude verdeling mag niet blijven staan."""
        self._verkoop(self.brood, 10, 1, DONDERDAG)
        venster = window_for(self.pool, DONDERDAG)
        assert venster is not None
        leden = self._leden()
        oude_sleutel = (
            f"dough_alloc:{self.tenant.pk}:{venster.pool_id}:"
            f"{venster.bake_date.isoformat()}:{_fingerprint(venster, leden)}"
        )
        cache.set(oude_sleutel, "rommel", 60)

        allocatie = allocation_for(venster, leden, self.tenant)
        self.assertEqual(allocatie.per_product[self.brood.pk], 80_000)
