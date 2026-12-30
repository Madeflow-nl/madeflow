"""Tests voor de archiveer-service (massabalans-archief C2).

Hoeksteen = reproduceerbaarheid: het archief pint de cijfers op exportmoment, een latere
ordermutatie mag het archief niet meer raken (het scherm leest uit ``data``, herberekent nooit).
Plus: Decimal-round-trip zonder float, fail-closed bij lege/niet-bio, append-only, tenant-isolatie.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from sourcing.models import MassabalansArchief
from sourcing.services.massabalans import MassabalansRegel, compute_massabalans
from sourcing.services.massabalans_archief import (
    archiveer_massabalans,
    json_naar_regels,
    regels_naar_json,
)
from sourcing.tests.test_services_massabalans import (
    IN_PERIODE,
    PERIODE_END,
    PERIODE_START,
    MassabalansTestMixin,
)


class ArchiveerMassabalansTests(MassabalansTestMixin, FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._maak_bio_product()
        # Bevestigde levering (ingekocht > 0) + afgeronde order (verbruikt > 0) zodat
        # de massabalans echte, mutatie-gevoelige cijfers heeft.
        self._levering(Decimal("50000"), "g", IN_PERIODE)
        self._order(qty=2, status="completed", production_date=IN_PERIODE)

    def _regel_uit_data(self, archief: MassabalansArchief) -> MassabalansRegel:
        regels = json_naar_regels(archief.data)
        return next(r for r in regels if r.ingredient_id == self.bio_ingredient.id)

    def test_cijfers_gepind_latere_mutatie_raakt_archief_niet(self) -> None:
        """Hoeksteen: archiveer -> muteer order -> archief leest uit data, verandert niet."""
        archief = archiveer_massabalans(self.tenant, PERIODE_START, PERIODE_END)
        assert archief is not None
        verbruikt_bij_archief = self._regel_uit_data(archief).verbruikt_g

        # Mutatie ná archivering: extra afgeronde order in dezelfde periode.
        self._order(qty=10, status="completed", production_date=IN_PERIODE)

        # Het archief blijft staan op de gepinde cijfers...
        archief.refresh_from_db()
        self.assertEqual(self._regel_uit_data(archief).verbruikt_g, verbruikt_bij_archief)
        # ...terwijl een live herberekening wél meeschuift (bewijst dat pinning iets doet).
        live = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)
        live_regel = next(r for r in live if r.ingredient_id == self.bio_ingredient.id)
        self.assertGreater(live_regel.verbruikt_g, verbruikt_bij_archief)

    def test_decimal_round_trip_geen_float(self) -> None:
        """data JSON -> json_naar_regels == live compute (exacte Decimal, geen float)."""
        archief = archiveer_massabalans(self.tenant, PERIODE_START, PERIODE_END)
        assert archief is not None

        terug = json_naar_regels(archief.data)
        # Zonder mutatie is de teruggelezen lijst gelijk aan een verse berekening.
        origineel = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)
        self.assertEqual(terug, origineel)
        # En het zijn echte Decimals (geen float-precisieverlies via JSON).
        for regel in terug:
            self.assertIsInstance(regel.ingekocht_g, Decimal)
            self.assertIsInstance(regel.verbruikt_g, Decimal)

    def test_begin_en_teldatums_round_trip(self) -> None:
        self._nulpunt(gram="1500")
        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        terug = json_naar_regels(regels_naar_json(regels))

        self.assertEqual(terug, regels)
        regel = next(r for r in terug if r.ingredient_id == self.bio_ingredient.id)
        self.assertEqual((regel.begin_g, regel.begin_bron), (Decimal("1500"), date(2026, 4, 30)))

    def test_archief_in_het_oude_formaat_opent_met_begin_onbekend(self) -> None:
        oud = {
            "ingredient_id": 7,
            "naam": "Bio Spelt",
            "ingekocht_g": "1000",
            "verbruikt_g": "400",
            "verwacht_g": "600",
            "geteld_g": None,
            "drift_g": None,
            "meetbaar": True,
            "drift_status": "geen_telling",
        }

        [regel] = json_naar_regels([oud])

        self.assertEqual(regel.verwacht_g, Decimal("600"))
        self.assertIsNone(regel.begin_g)
        self.assertIsNone(regel.begin_bron)
        self.assertIsNone(regel.drift_sinds)

    def test_serialisatie_decimals_als_string(self) -> None:
        """In het opgeslagen data-veld staan Decimals als string, nooit als float."""
        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)
        data = regels_naar_json(regels)
        self.assertTrue(data)
        for rij in data:
            self.assertIsInstance(rij["ingekocht_g"], str)
            self.assertIsInstance(rij["verbruikt_g"], str)
            # nullable velden: None of string, nooit float
            self.assertIn(type(rij["verwacht_g"]), (str, type(None)))

    def test_append_only_tweede_archief_laat_eerste_ongemoeid(self) -> None:
        """2x archiveren zelfde periode -> 2 rijen, de eerste blijft ongewijzigd."""
        eerste = archiveer_massabalans(self.tenant, PERIODE_START, PERIODE_END)
        assert eerste is not None
        eerste_data = list(eerste.data)

        tweede = archiveer_massabalans(self.tenant, PERIODE_START, PERIODE_END)
        assert tweede is not None

        self.assertNotEqual(eerste.pk, tweede.pk)
        self.assertEqual(MassabalansArchief.objects.for_tenant(self.tenant).count(), 2)
        eerste.refresh_from_db()
        self.assertEqual(eerste.data, eerste_data)

    def test_pdf_bestand_opgeslagen(self) -> None:
        """Het archief krijgt een opgeslagen PDF met onraadbare massabalans-filename."""
        archief = archiveer_massabalans(self.tenant, PERIODE_START, PERIODE_END)
        assert archief is not None
        self.assertTrue(archief.pdf_file.name)
        self.assertIn("massabalans-", archief.pdf_file.name)
        self.assertTrue(archief.pdf_file.name.endswith(".pdf"))


class ArchiveerLegeMassabalansTests(FrozenTimeMixin, MadeFlowTestCase):
    """Fail-closed: zonder bio-activiteit ontstaat er geen (leeg) archief."""

    def test_lege_niet_bio_massabalans_geeft_geen_archief(self) -> None:
        resultaat = archiveer_massabalans(self.tenant, PERIODE_START, PERIODE_END)
        self.assertIsNone(resultaat)
        self.assertEqual(MassabalansArchief.objects.for_tenant(self.tenant).count(), 0)


class ArchiveerTenantIsolatieTests(MassabalansTestMixin, FrozenTimeMixin, TwoTenantTestCase):
    """Een archief van tenant A is niet zichtbaar voor tenant B."""

    def setUp(self) -> None:
        super().setUp()
        self._maak_bio_product()
        self._levering(Decimal("50000"), "g", IN_PERIODE)

    def test_archief_is_tenant_gescoopt(self) -> None:
        archief = archiveer_massabalans(self.tenant, PERIODE_START, PERIODE_END)
        assert archief is not None
        self.assertEqual(MassabalansArchief.objects.for_tenant(self.tenant).count(), 1)
        self.assertEqual(MassabalansArchief.objects.for_tenant(self.other_tenant).count(), 0)
