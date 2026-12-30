"""Tests voor het deeg-venster: van afhaaldatum naar bak, en de dag-uitzondering."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import DoughPool, DoughPoolOverride
from products.services.dough_layer import vrije_grammen
from products.services.dough_window import _window_from_schedule, window_for, windows_for

# Vaste week in 2026: ma 31 aug t/m zo 6 sep. Geen live klok, dus geen
# weekdag-flakiness (determinisme-guardrail).
MAANDAG = date(2026, 8, 31)
WOENSDAG = date(2026, 9, 2)
DONDERDAG = date(2026, 9, 3)
VRIJDAG = date(2026, 9, 4)
ZATERDAG = date(2026, 9, 5)
ZONDAG = date(2026, 9, 6)
VOLGENDE_MAANDAG = date(2026, 9, 7)


def _dicht() -> dict[str, object]:
    return {"bakes": False, "kilos": "0", "serves": []}


def _bakt(kilos: str, serves: list[int]) -> dict[str, object]:
    return {"bakes": True, "kilos": kilos, "serves": serves}


def _schema(**bakdagen: dict[str, object]) -> dict[str, object]:
    """Weekschema waarin alleen de genoemde dagen bakken.

    Sleutel "d3" betekent weekdag 3 (woensdag).
    """
    schema: dict[str, object] = {str(i): _dicht() for i in range(1, 8)}
    for sleutel, waarde in bakdagen.items():
        schema[sleutel.removeprefix("d")] = waarde
    return schema


class WindowFromScheduleTests(MadeFlowTestCase):
    """Woensdag bakt voor donderdag en vrijdag."""

    def setUp(self) -> None:
        super().setUp()
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg",
            tenant=self.tenant,
            bake_schedule=_schema(d3=_bakt("80.000", [4, 5])),
        )

    def test_donderdag_en_vrijdag_delen_hetzelfde_venster(self) -> None:
        """Beide afhaaldagen komen uit dezelfde bak en dus uit dezelfde kilo's."""
        donderdag = window_for(self.pool, DONDERDAG)
        vrijdag = window_for(self.pool, VRIJDAG)
        assert donderdag is not None
        assert vrijdag is not None
        self.assertEqual(donderdag, vrijdag)
        self.assertEqual(donderdag.bake_date, WOENSDAG)
        self.assertEqual(donderdag.kilos, Decimal("80.000"))
        self.assertEqual(donderdag.pickup_dates, (DONDERDAG, VRIJDAG))
        self.assertEqual(donderdag.start, DONDERDAG)
        self.assertEqual(donderdag.end, VRIJDAG)

    def test_kilos_ook_in_gram(self) -> None:
        """De pot telt in gram, want zo weegt een product."""
        venster = window_for(self.pool, DONDERDAG)
        assert venster is not None
        self.assertEqual(venster.grams, Decimal("80000.000"))

    def test_dag_zonder_bak_levert_geen_venster(self) -> None:
        """Geen venster is geen plafond, niet een plafond van nul."""
        self.assertIsNone(window_for(self.pool, ZATERDAG))
        self.assertIsNone(window_for(self.pool, MAANDAG))

    def test_zelfde_datum_levert_altijd_hetzelfde_venster(self) -> None:
        """Deterministisch: geen live klok, geen volgorde-afhankelijkheid."""
        self.assertEqual(window_for(self.pool, VRIJDAG), window_for(self.pool, VRIJDAG))

    def test_bak_op_de_dag_zelf(self) -> None:
        pool = DoughPool.objects.create(
            name="Zaterdagdeeg",
            tenant=self.tenant,
            bake_schedule=_schema(d6=_bakt("30.000", [6])),
        )
        venster = window_for(pool, ZATERDAG)
        assert venster is not None
        self.assertEqual(venster.bake_date, ZATERDAG)
        self.assertEqual(venster.pickup_dates, (ZATERDAG,))

    def test_bak_die_over_het_weekeinde_heen_bedient(self) -> None:
        """Zaterdag bakt voor maandag: de bak ligt twee dagen eerder, niet vijf later."""
        pool = DoughPool.objects.create(
            name="Weekenddeeg",
            tenant=self.tenant,
            bake_schedule=_schema(d6=_bakt("50.000", [6, 7, 1])),
        )
        venster = window_for(pool, VOLGENDE_MAANDAG)
        assert venster is not None
        self.assertEqual(venster.bake_date, ZATERDAG)
        self.assertEqual(venster.pickup_dates, (ZATERDAG, ZONDAG, VOLGENDE_MAANDAG))
        self.assertEqual(venster.start, ZATERDAG)
        self.assertEqual(venster.end, VOLGENDE_MAANDAG)


class WindowFailClosedTests(MadeFlowTestCase):
    """Elke onbruikbare inrichting levert geen venster op, nooit nul kilo."""

    def test_leeg_weekschema_levert_geen_venster(self) -> None:
        pool = DoughPool.objects.create(name="Leeg", tenant=self.tenant, bake_schedule={})
        self.assertIsNone(window_for(pool, DONDERDAG))

    def test_schema_zonder_enkele_bakdag_levert_geen_venster(self) -> None:
        pool = DoughPool.objects.create(
            name="Alles dicht", tenant=self.tenant, bake_schedule=_schema()
        )
        self.assertIsNone(window_for(pool, DONDERDAG))

    def test_inactieve_pot_levert_geen_venster(self) -> None:
        pool = DoughPool.objects.create(
            name="Uit",
            tenant=self.tenant,
            is_active=False,
            bake_schedule=_schema(d3=_bakt("80.000", [4, 5])),
        )
        self.assertIsNone(window_for(pool, DONDERDAG))

    def test_twee_bakdagen_op_dezelfde_afhaaldag_tellen_op(self) -> None:
        """De bijbak hoort erbij, niet in plaats van."""
        pool = DoughPool.objects.create(
            name="Dubbel",
            tenant=self.tenant,
            bake_schedule=_schema(d2=_bakt("40.000", [4]), d3=_bakt("80.000", [4])),
        )
        venster = window_for(pool, DONDERDAG)
        assert venster is not None
        self.assertEqual(venster.kilos, Decimal("120.000"))
        self.assertEqual(len(venster.bake_dates), 2)

    def test_kilos_als_getal_levert_geen_venster(self) -> None:
        pool = DoughPool.objects.create(
            name="Rot",
            tenant=self.tenant,
            bake_schedule=_schema(d3={"bakes": True, "kilos": 80.0, "serves": [4]}),
        )
        self.assertIsNone(window_for(pool, DONDERDAG))

    def test_bakdag_zonder_afhaaldagen_levert_geen_venster(self) -> None:
        pool = DoughPool.objects.create(
            name="Dood deeg",
            tenant=self.tenant,
            bake_schedule=_schema(d3={"bakes": True, "kilos": "80.000", "serves": []}),
        )
        self.assertIsNone(window_for(pool, DONDERDAG))


class WindowOverrideTests(MadeFlowTestCase):
    """De dag-uitzondering hangt aan de bakdag en wint van het weekschema."""

    def setUp(self) -> None:
        super().setUp()
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg",
            tenant=self.tenant,
            bake_schedule=_schema(d3=_bakt("80.000", [4, 5])),
        )

    def test_uitzondering_wint_van_het_weekschema(self) -> None:
        DoughPoolOverride.objects.create(
            pool=self.pool, date=WOENSDAG, kilos=Decimal("40.000"), tenant=self.tenant
        )
        venster = window_for(self.pool, DONDERDAG)
        assert venster is not None
        self.assertEqual(venster.kilos, Decimal("40.000"))

    def test_uitzondering_geldt_voor_alle_afhaaldagen_van_die_bak(self) -> None:
        """Een bak is een bak: donderdag en vrijdag krijgen samen de kleinere pot."""
        DoughPoolOverride.objects.create(
            pool=self.pool, date=WOENSDAG, kilos=Decimal("40.000"), tenant=self.tenant
        )
        donderdag = window_for(self.pool, DONDERDAG)
        vrijdag = window_for(self.pool, VRIJDAG)
        assert donderdag is not None
        assert vrijdag is not None
        self.assertEqual(donderdag.kilos, Decimal("40.000"))
        self.assertEqual(vrijdag.kilos, Decimal("40.000"))

    def test_nul_kilo_uitzondering_zet_de_bak_stil(self) -> None:
        DoughPoolOverride.objects.create(
            pool=self.pool, date=WOENSDAG, kilos=Decimal("0.000"), tenant=self.tenant
        )
        venster = window_for(self.pool, DONDERDAG)
        assert venster is not None
        self.assertEqual(venster.kilos, Decimal("0.000"))

    def test_uitzondering_op_de_afhaaldag_telt_niet(self) -> None:
        """De uitzondering hoort op de bakdag; op donderdag zetten doet niets."""
        DoughPoolOverride.objects.create(
            pool=self.pool, date=DONDERDAG, kilos=Decimal("40.000"), tenant=self.tenant
        )
        venster = window_for(self.pool, DONDERDAG)
        assert venster is not None
        self.assertEqual(venster.kilos, Decimal("80.000"))


class WindowTenantIsolationTests(TwoTenantTestCase):
    """Een uitzondering van een andere bakkerij raakt dit venster nooit."""

    def setUp(self) -> None:
        super().setUp()
        self.schema = _schema(d3=_bakt("80.000", [4, 5]))
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=self.schema
        )
        self.andere_pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.other_tenant, bake_schedule=self.schema
        )

    def test_uitzondering_van_andere_tenant_lekt_niet(self) -> None:
        DoughPoolOverride.objects.create(
            pool=self.andere_pool,
            date=WOENSDAG,
            kilos=Decimal("5.000"),
            tenant=self.other_tenant,
        )
        venster = window_for(self.pool, DONDERDAG)
        assert venster is not None
        self.assertEqual(venster.kilos, Decimal("80.000"))

    def test_bulk_lekt_geen_uitzondering_over_de_grens(self) -> None:
        DoughPoolOverride.objects.create(
            pool=self.andere_pool,
            date=WOENSDAG,
            kilos=Decimal("5.000"),
            tenant=self.other_tenant,
        )
        vensters = windows_for([self.pool], DONDERDAG)
        self.assertEqual(vensters[self.pool.pk].kilos, Decimal("80.000"))


class WindowsForBulkTests(MadeFlowTestCase):
    """De bulk-variant: een vast aantal queries voor de hele webshop-lijst."""

    def setUp(self) -> None:
        super().setUp()
        self.potten = [
            DoughPool.objects.create(
                name=f"Deeg {index}",
                tenant=self.tenant,
                bake_schedule=_schema(d3=_bakt("80.000", [4, 5])),
            )
            for index in range(6)
        ]

    def test_een_query_voor_alle_potten(self) -> None:
        with self.assertNumQueries(1):
            vensters = windows_for(self.potten, DONDERDAG)
        self.assertEqual(len(vensters), 6)

    def test_bulk_geeft_hetzelfde_als_los(self) -> None:
        DoughPoolOverride.objects.create(
            pool=self.potten[0], date=WOENSDAG, kilos=Decimal("30.000"), tenant=self.tenant
        )
        vensters = windows_for(self.potten, DONDERDAG)
        for pool in self.potten:
            self.assertEqual(vensters[pool.pk], window_for(pool, DONDERDAG))

    def test_pot_zonder_venster_ontbreekt_in_de_uitkomst(self) -> None:
        uit = DoughPool.objects.create(
            name="Uit",
            tenant=self.tenant,
            is_active=False,
            bake_schedule=_schema(d3=_bakt("80.000", [4, 5])),
        )
        vensters = windows_for([*self.potten, uit], DONDERDAG)
        self.assertNotIn(uit.pk, vensters)
        self.assertEqual(len(vensters), 6)

    def test_geen_potten_doet_geen_query(self) -> None:
        with self.assertNumQueries(0):
            self.assertEqual(windows_for([], DONDERDAG), {})

    def test_generator_als_invoer_werkt(self) -> None:
        """Intern wordt de reeks twee keer doorlopen; dat mag niet stil leeglopen."""
        vensters = windows_for((pool for pool in self.potten), DONDERDAG)
        self.assertEqual(len(vensters), 6)


class BijbakTests(MadeFlowTestCase):
    """Vrijdag voor het weekend, zaterdag nog bijmaken voor zondag.

    De vraag van de bakker: telt zondag dan bij elkaar op? Ja, en zaterdag niet,
    want de bijbak van zaterdag bestaat op zaterdagochtend nog niet voor de
    zaterdagverkoop. Dat volgt vanzelf uit de bakdatum: een bak ligt altijd op of
    voor de dag die hij bedient.
    """

    ZATERDAG = date(2026, 4, 18)
    ZONDAG = date(2026, 4, 19)

    def setUp(self) -> None:
        super().setUp()
        schema: dict[str, object] = {
            str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
        }
        schema["5"] = {"bakes": True, "kilos": "100.000", "serves": [6, 7]}  # vrijdag: za + zo
        schema["6"] = {"bakes": True, "kilos": "40.000", "serves": [7]}  # zaterdag: zo
        self.pool = DoughPool.objects.create(
            name="Weekenddeeg", tenant=self.tenant, bake_schedule=schema
        )

    def test_beide_dagen_zien_dezelfde_bakken(self) -> None:
        """Het venster is de hele samenhangende groep; wat een DAG kan komt uit
        de toewijzing (``vrije_grammen``), niet uit dit totaal."""
        for dag in (self.ZATERDAG, self.ZONDAG):
            venster = window_for(self.pool, dag)
            assert venster is not None
            self.assertEqual(venster.kilos, Decimal("140.000"))
            self.assertEqual(venster.bake_dates, (date(2026, 4, 17), date(2026, 4, 18)))

    def test_zaterdag_kan_alleen_uit_de_vrijdagbak_putten(self) -> None:
        """De bijbak van zaterdag bedient zondag, dus zaterdag heeft er niets aan."""
        venster = window_for(self.pool, self.ZATERDAG)
        assert venster is not None
        self.assertEqual(vrije_grammen(venster, {}, self.ZATERDAG), Decimal("100000.000"))

    def test_zondag_put_uit_beide_bakken(self) -> None:
        venster = window_for(self.pool, self.ZONDAG)
        assert venster is not None
        self.assertEqual(vrije_grammen(venster, {}, self.ZONDAG), Decimal("140000.000"))

    def test_zondagorders_belasten_eerst_de_bijbak(self) -> None:
        """Anders blokkeert een zondagorder de zaterdagverkoop zonder reden."""
        venster = window_for(self.pool, self.ZATERDAG)
        assert venster is not None
        verbruik = {self.ZONDAG: Decimal("40000")}
        self.assertEqual(vrije_grammen(venster, verbruik, self.ZATERDAG), Decimal("100000.000"))

    def test_zaterdagorders_gaan_wel_van_de_vrijdagbak_af(self) -> None:
        """Zaterdag kan alleen daaruit, dus zondag houdt de bijbak over."""
        venster = window_for(self.pool, self.ZONDAG)
        assert venster is not None
        verbruik = {self.ZATERDAG: Decimal("100000")}
        self.assertEqual(vrije_grammen(venster, verbruik, self.ZONDAG), Decimal("40000.000"))

    def test_beide_dagen_delen_dezelfde_telling(self) -> None:
        """Wat zaterdag verkocht wordt, gaat af van wat er zondag nog is."""
        venster = window_for(self.pool, self.ZONDAG)
        assert venster is not None
        self.assertEqual(venster.pickup_dates, (self.ZATERDAG, self.ZONDAG))

    def test_een_uitzondering_raakt_alleen_zijn_eigen_bak(self) -> None:
        """Minder bijmaken op zaterdag laat de vrijdagbak staan."""
        DoughPoolOverride.objects.create(
            pool=self.pool, date=date(2026, 4, 18), kilos=Decimal("10.000"), tenant=self.tenant
        )
        zondag = window_for(self.pool, self.ZONDAG)
        assert zondag is not None
        self.assertEqual(zondag.kilos, Decimal("110.000"))
        self.assertEqual(vrije_grammen(zondag, {}, self.ZONDAG), Decimal("110000.000"))
        zaterdag = window_for(self.pool, self.ZATERDAG)
        assert zaterdag is not None
        self.assertEqual(vrije_grammen(zaterdag, {}, self.ZATERDAG), Decimal("100000.000"))

    def test_de_sleutel_van_het_venster_is_de_eerste_bak(self) -> None:
        """Vastgehouden deeg en de bewaarde verdeling hangen daaraan; een bijbak
        er later bij mag die sleutel niet verschuiven."""
        venster = window_for(self.pool, self.ZONDAG)
        assert venster is not None
        self.assertEqual(venster.bake_date, date(2026, 4, 17))


class WeggelopenSchemaTest(SimpleTestCase):
    """Een schema dat de validator nooit meer doorlaat, maar wel opgeslagen kan staan.

    De sluiting die de bakken bij een afhaaldag zoekt mag daar niet op vastlopen:
    een pot met zulke data legde anders elke webshop-pagina plat.
    """

    def test_venster_blijft_eindig_bij_een_terugbakkend_schema(self) -> None:
        schema = {str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)}
        schema["6"] = {"bakes": True, "kilos": "100.000", "serves": [6, 7, 1]}
        schema["1"] = {"bakes": True, "kilos": "40.000", "serves": [1, 6]}
        pool = DoughPool(pk=1, is_active=True, bake_schedule=schema)

        window = _window_from_schedule(pool, date(2026, 8, 29))

        assert window is not None
        self.assertLessEqual(len(window.bakken), 7)
        self.assertLessEqual((window.end - window.start).days, 12)


class BakBronTests(MadeFlowTestCase):
    """Een bak onthoudt of zijn kilo's uit het weekschema of uit een uitzondering komen."""

    def setUp(self) -> None:
        super().setUp()
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg",
            tenant=self.tenant,
            bake_schedule=_schema(d3=_bakt("80.000", [4, 5])),
        )

    def test_zonder_uitzondering_komt_de_bron_uit_het_weekschema(self) -> None:
        venster = window_for(self.pool, DONDERDAG)
        assert venster is not None
        bak = venster.bakken[0]
        self.assertFalse(bak.is_override)
        self.assertIsNone(bak.schedule_kilos)

    def test_met_uitzondering_blijft_het_weekschema_zichtbaar(self) -> None:
        """De modal moet 'uitzondering (weekschema 80)' kunnen tonen."""
        DoughPoolOverride.objects.create(
            pool=self.pool, date=WOENSDAG, kilos=Decimal("40.000"), tenant=self.tenant
        )
        venster = window_for(self.pool, DONDERDAG)
        assert venster is not None
        bak = venster.bakken[0]
        self.assertTrue(bak.is_override)
        self.assertEqual(bak.kilos, Decimal("40.000"))
        self.assertEqual(bak.schedule_kilos, Decimal("80.000"))

    def test_de_bron_komt_ook_via_het_bulk_pad_mee(self) -> None:
        DoughPoolOverride.objects.create(
            pool=self.pool, date=WOENSDAG, kilos=Decimal("40.000"), tenant=self.tenant
        )
        vensters = windows_for([self.pool], DONDERDAG)
        bak = vensters[self.pool.pk].bakken[0]
        self.assertTrue(bak.is_override)
        self.assertEqual(bak.schedule_kilos, Decimal("80.000"))
