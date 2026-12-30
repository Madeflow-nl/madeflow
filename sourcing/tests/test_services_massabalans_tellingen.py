"""Massabalans van telling naar telling: vensters, beginvoorraad en de telling aan het eind van de dag."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import Voorraadtelling
from sourcing.services.massabalans import (
    DriftStatus,
    MassabalansRegel,
    compute_massabalans,
    massabalans_doelen,
    stroom,
)
from sourcing.services.massabalans_tellingen import (
    Stroom,
    Telling,
    Vensters,
    beginvoorraad,
    laatste_voor,
    tellingen_tot,
)
from sourcing.tests.test_services_massabalans import MassabalansTestMixin

TELDAG = date(2026, 4, 10)
START = date(2026, 5, 1)
END = date(2026, 5, 31)


class TellingenTestMixin(MassabalansTestMixin):
    def _tel(self, dag: date, gram: str, ingredient: Ingredient | None = None) -> None:
        Voorraadtelling.objects.create(
            tenant=self.tenant,
            ingredient=ingredient or self.bio_ingredient,
            teldatum=dag,
            getelde_hoeveelheid=Decimal(gram),
        )

    def _vensters(
        self, start: date = START, end: date = END
    ) -> tuple[dict[int, list[Telling]], Vensters]:
        doelen = massabalans_doelen(self.tenant)
        tellingen = tellingen_tot(self.tenant, end, doelen)
        bron = lambda van, tot: stroom(self.tenant, van, tot, doelen)  # noqa: E731
        return tellingen, Vensters(bron)

    def _begin(self, start: date = START) -> tuple[Decimal | None, date | None]:
        tellingen, vensters = self._vensters(start)
        ingredient_id = self.bio_ingredient.id
        return beginvoorraad(ingredient_id, tellingen.get(ingredient_id, []), start, vensters)


class BeginvoorraadTests(TellingenTestMixin, FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._maak_bio_product()

    def test_telling_plus_stroom_tot_de_dag_voor_start(self) -> None:
        self._tel(TELDAG, "50000")
        self._levering(Decimal("25"), "kg", date(2026, 4, 20))
        self._order(qty=3, status="completed", production_date=date(2026, 4, 25))
        self._levering(Decimal("10"), "kg", START)  # in de periode: niet in het begin

        begin, anker = self._begin()

        self.assertEqual(anker, TELDAG)
        self.assertEqual(begin, Decimal("75000") - self._verwacht_verbruik_g(3))

    def test_telling_op_de_dag_voor_start_is_het_begin(self) -> None:
        self._tel(date(2026, 4, 30), "12000")

        self.assertEqual(self._begin(), (Decimal("12000"), date(2026, 4, 30)))

    def test_levering_op_de_teldag_zit_in_de_telling(self) -> None:
        self._levering(Decimal("25"), "kg", TELDAG)
        self._tel(TELDAG, "40000")

        begin, _ = self._begin()

        self.assertEqual(begin, Decimal("40000"))

    def test_zonder_eerdere_telling_is_het_begin_onbekend(self) -> None:
        self._levering(Decimal("25"), "kg", date(2026, 4, 20))
        self._tel(date(2026, 5, 10), "20000")  # in de periode: geen begin

        self.assertEqual(self._begin(), (None, None))

    def test_laatste_telling_voor_start_wint(self) -> None:
        self._tel(date(2026, 3, 1), "99000")
        self._tel(TELDAG, "50000")

        self.assertEqual(self._begin(), (Decimal("50000"), TELDAG))

    def test_correctie_op_dezelfde_dag_vervangt_de_telling(self) -> None:
        self._tel(TELDAG, "50000")
        self._tel(TELDAG, "45000")

        self.assertEqual(self._begin(), (Decimal("45000"), TELDAG))

    def test_telling_van_een_deel_telt_bij_het_doel(self) -> None:
        eieren = Ingredient.objects.create(tenant=self.tenant, name="Testeieren", is_organic=True)
        Ingredient.objects.filter(pk=self.bio_ingredient.pk).update(telt_in_massabalans_als=eieren)
        self._tel(TELDAG, "1000", eieren)
        self._tel(TELDAG, "300")  # het deel

        tellingen, vensters = self._vensters()

        self.assertEqual(tellingen[eieren.id], [Telling(TELDAG, Decimal("1300"))])
        self.assertNotIn(self.bio_ingredient.id, tellingen)
        self.assertEqual(
            beginvoorraad(eieren.id, tellingen[eieren.id], START, vensters),
            (Decimal("1300"), TELDAG),
        )

    def test_telling_van_een_andere_bakkerij_telt_niet(self) -> None:
        ander = Tenant.objects.create(name="Andere bakkerij", slug="andere-tellingen")
        vreemd = Ingredient.objects.create(tenant=ander, name="Vreemd meel", is_organic=True)
        Voorraadtelling.objects.create(
            tenant=ander, ingredient=vreemd, teldatum=TELDAG, getelde_hoeveelheid=Decimal("5")
        )

        tellingen, _ = self._vensters()

        self.assertEqual(tellingen, {})


class VenstersTests(TellingenTestMixin, FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._maak_bio_product()

    def test_laatste_voor_negeert_de_telling_op_de_dag_zelf(self) -> None:
        lijst = [Telling(date(2026, 4, 1), Decimal("1")), Telling(START, Decimal("2"))]

        self.assertEqual(laatste_voor(lijst, START), lijst[0])
        self.assertIsNone(laatste_voor(lijst, date(2026, 4, 1)))

    def test_elk_venster_wordt_een_keer_berekend(self) -> None:
        aanroepen: list[tuple[date, date]] = []

        def bron(van: date, tot: date) -> Stroom:
            aanroepen.append((van, tot))
            return Stroom()

        vensters = Vensters(bron)
        vensters.tussen(date(2026, 4, 1), END)
        vensters.tussen(date(2026, 4, 1), END)
        vensters.tussen(date(2026, 4, 30), END)

        self.assertEqual(aanroepen, [(date(2026, 4, 2), END), (START, END)])

    def test_een_oud_anker_trekt_geen_latere_teldatums_binnen(self) -> None:
        """Koude blik 23 nov 2026: één lang geleden geteld ingrediënt mag niet elk venster openen."""
        oud = Ingredient.objects.create(tenant=self.tenant, name="Testmeel oud", is_organic=True)
        self._tel(date(2025, 1, 6), "1000", oud)
        for week in range(1, 15):
            self._tel(date(2026, 1, 1) + (date(2026, 1, 8) - date(2026, 1, 1)) * week, "500")
        aanroepen: list[tuple[date, date]] = []
        doelen = massabalans_doelen(self.tenant)

        def bron(van: date, tot: date) -> Stroom:
            aanroepen.append((van, tot))
            return stroom(self.tenant, van, tot, doelen)

        with patch(
            "sourcing.services.massabalans.stroom", side_effect=lambda t, v, e, d: bron(v, e)
        ):
            compute_massabalans(self.tenant, START, END)

        self.assertLessEqual(len(aanroepen), 3)  # periode + twee verschillende ankers

    def test_queries_groeien_niet_met_ingredienten(self) -> None:
        self._tel(TELDAG, "1000")
        with CaptureQueriesContext(connection) as een:
            self._begin()
        for n in range(4):
            extra = Ingredient.objects.create(
                tenant=self.tenant, name=f"Testmeel {n}", is_organic=True
            )
            self._tel(TELDAG, "500", extra)

        with CaptureQueriesContext(connection) as vijf:
            self._begin()

        self.assertEqual(len(vijf), len(een))


class VanTellingNaarTellingTests(TellingenTestMixin, FrozenTimeMixin, MadeFlowTestCase):
    """``compute_massabalans``: begin + in - uit, en de drift tegen de vorige telling."""

    def setUp(self) -> None:
        super().setUp()
        self._maak_bio_product()

    def _r(self) -> MassabalansRegel:
        regels = compute_massabalans(self.tenant, START, END)
        return next(r for r in regels if r.ingredient_id == self.bio_ingredient.id)

    def test_begin_plus_in_min_uit(self) -> None:
        self._tel(TELDAG, "50000")
        self._levering(Decimal("10"), "kg", date(2026, 4, 20))
        self._levering(Decimal("25"), "kg", date(2026, 5, 4))
        self._order(qty=2, status="completed", production_date=date(2026, 5, 5))

        r = self._r()

        self.assertEqual((r.begin_g, r.begin_bron), (Decimal("60000"), TELDAG))
        self.assertEqual(r.ingekocht_g, Decimal("25000"))
        self.assertEqual(r.verwacht_g, Decimal("85000") - self._verwacht_verbruik_g(2))

    def test_drift_tegen_de_vorige_telling_voor_de_periode(self) -> None:
        self._tel(TELDAG, "50000")
        self._levering(Decimal("25"), "kg", date(2026, 4, 20))
        self._tel(date(2026, 5, 3), "70000")  # 75 kg verwacht, 5 kg weg
        self._levering(
            Decimal("10"), "kg", date(2026, 5, 20)
        )  # na de telling: telt niet in de drift

        r = self._r()

        self.assertEqual(r.geteld_g, Decimal("70000"))
        self.assertEqual(r.drift_g, Decimal("-5000"))
        self.assertEqual(r.drift_sinds, TELDAG)
        self.assertEqual(r.drift_status, DriftStatus.BUITEN_MARGE)  # 5% van 25 kg = 1,25 kg

    def test_twee_tellingen_in_de_periode_laatste_interval_telt(self) -> None:
        self._tel(date(2026, 5, 2), "10000")
        self._levering(Decimal("20"), "kg", date(2026, 5, 10))
        self._tel(date(2026, 5, 15), "29800")

        r = self._r()

        self.assertIsNone(r.begin_g)
        self.assertEqual(r.drift_g, Decimal("-200"))
        self.assertEqual(r.drift_sinds, date(2026, 5, 2))
        self.assertEqual(r.drift_status, DriftStatus.BINNEN_MARGE)  # 5% van 20 kg = 1 kg

    def test_eerste_telling_ooit_is_een_nulpunt(self) -> None:
        self._levering(Decimal("25"), "kg", date(2026, 5, 2))
        self._tel(date(2026, 5, 3), "1000")

        r = self._r()

        self.assertEqual(r.geteld_g, Decimal("1000"))
        self.assertIsNone(r.drift_g)
        self.assertIsNone(r.verwacht_g)
        self.assertEqual(r.drift_status, DriftStatus.GEEN_TELLING)

    def test_meer_verbruikt_dan_er_sinds_de_telling_kon_zijn_is_een_rode_vlag(self) -> None:
        self._tel(TELDAG, "500")
        self._order(qty=2, status="completed", production_date=date(2026, 5, 6))

        self.assertEqual(self._r().drift_status, DriftStatus.RODE_VLAG)

    def test_niet_meetbare_levering_voor_de_periode_maakt_het_begin_niet_meetbaar(self) -> None:
        self._tel(TELDAG, "500")
        self._levering(Decimal("4"), "stuks", date(2026, 4, 20))

        r = self._r()

        self.assertFalse(r.meetbaar)
        self.assertIsNone(r.begin_g)
        self.assertEqual(r.drift_status, DriftStatus.NIET_MEETBAAR)
