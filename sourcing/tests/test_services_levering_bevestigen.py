"""Tests voor ``bevestig_levering``: grenzen 1-3, toch met reden, idempotent, tenant-isolatie."""

from __future__ import annotations

from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.models import ActivityLog, Tenant
from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import (
    BonControleStatus,
    Levering,
    Leveringsregel,
    LeveringStatus,
    RegelSoort,
    Supplier,
)
from sourcing.services.levering_bevestigen import BevestigFout, bevestig_levering


class BevestigLeveringTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Testmolen")
        self.ingredient = Ingredient.objects.create(tenant=self.tenant, name="Testbloem")
        self.levering = Levering.objects.create(
            tenant=self.tenant, supplier=self.supplier, controle_status=BonControleStatus.ROND
        )

    def _regel(self, **velden: object) -> Leveringsregel:
        basis: dict[str, object] = {
            "levering": self.levering,
            "ruwe_naam": "Tarwebloem 25 kg",
            "ingredient": self.ingredient,
            "hoeveelheid": Decimal("10"),
            "eenheid": "stuks",
            "netto_gewicht_g": Decimal("250000"),
        }
        basis.update(velden)
        return Leveringsregel.objects.create(**basis)

    def _logs(self) -> int:
        return ActivityLog.objects.filter(action="levering_bevestigd").count()

    # --- happy path ---

    def test_ronde_bon_wordt_bevestigd_en_gelogd(self) -> None:
        self._regel()

        bevestig_levering(self.levering, actor=self.user)

        self.levering.refresh_from_db()
        self.assertEqual(self.levering.status, LeveringStatus.BEVESTIGD)
        self.assertEqual(self._logs(), 1)

    def test_bon_zonder_prijzen_mag(self) -> None:
        self.levering.controle_status = BonControleStatus.GEEN_PRIJZEN
        self.levering.save(update_fields=["controle_status"])
        self._regel()

        bevestig_levering(self.levering, actor=self.user)

        self.assertEqual(self.levering.status, LeveringStatus.BEVESTIGD)

    def test_kg_op_de_bon_zonder_netto_telt_als_bekend_gewicht(self) -> None:
        # Besluit 1a (22 nov): "250 kg" op de bon is een bekend gewicht, ook zonder netto.
        self._regel(hoeveelheid=Decimal("250"), eenheid="kg", netto_gewicht_g=None)

        bevestig_levering(self.levering, actor=self.user)

        self.assertEqual(self.levering.status, LeveringStatus.BEVESTIGD)

    # --- grenzen ---

    def test_grens1_bon_niet_rond_weigert(self) -> None:
        self.levering.controle_status = BonControleStatus.SOM_WIJKT_AF
        self.levering.save(update_fields=["controle_status"])
        self._regel()

        with self.assertRaises(BevestigFout) as ctx:
            bevestig_levering(self.levering, actor=self.user)

        self.assertTrue(ctx.exception.toch_mogelijk)
        self.assertIn("rond", ctx.exception.redenen[0])
        self.levering.refresh_from_db()
        self.assertEqual(self.levering.status, LeveringStatus.CONCEPT)

    def test_grens2_regel_boven_400_kg_weigert(self) -> None:
        # Het voorval van 18 nov: 62.500 kg op één regel.
        self._regel(netto_gewicht_g=Decimal("62500000"))

        with self.assertRaises(BevestigFout) as ctx:
            bevestig_levering(self.levering, actor=self.user)

        self.assertIn("62500 kg", ctx.exception.redenen[0])
        self.assertEqual(self._logs(), 0)

    def test_grens2_geldt_ook_voor_kg_op_de_bon(self) -> None:
        self._regel(hoeveelheid=Decimal("500"), eenheid="kg", netto_gewicht_g=None)

        with self.assertRaises(BevestigFout):
            bevestig_levering(self.levering, actor=self.user)

    def test_grens3_gekoppelde_regel_zonder_gewicht_weigert(self) -> None:
        self._regel(hoeveelheid=Decimal("3"), eenheid="doos", netto_gewicht_g=None)

        with self.assertRaises(BevestigFout) as ctx:
            bevestig_levering(self.levering, actor=self.user)

        self.assertIn("gewicht is onbekend", ctx.exception.redenen[0])

    def test_grens3_negeert_ongekoppelde_en_kostenregels(self) -> None:
        self._regel(ingredient=None, eenheid="doos", netto_gewicht_g=None)
        self._regel(
            ruwe_naam="Rolcontainer",
            regel_soort=RegelSoort.KOSTEN,
            eenheid="stuks",
            netto_gewicht_g=None,
        )

        bevestig_levering(self.levering, actor=self.user)

        self.assertEqual(self.levering.status, LeveringStatus.BEVESTIGD)

    # --- toch bevestigen (besluit 3a) ---

    def test_toch_met_reden_bevestigt_en_logt_reden(self) -> None:
        self._regel(eenheid="doos", netto_gewicht_g=None)

        bevestig_levering(
            self.levering, actor=self.user, toch=True, reden="Dozen nagewogen, klopt."
        )

        self.assertEqual(self.levering.status, LeveringStatus.BEVESTIGD)
        log = ActivityLog.objects.get(action="levering_bevestigd")
        self.assertEqual(log.changes["toch_bevestigd"]["new"], "Dozen nagewogen, klopt.")
        self.assertIn("gewicht is onbekend", log.changes["grenzen"]["new"])

    def test_toch_met_te_korte_reden_weigert(self) -> None:
        self._regel(eenheid="doos", netto_gewicht_g=None)

        with self.assertRaises(BevestigFout):
            bevestig_levering(self.levering, actor=self.user, toch=True, reden="  klopt   ")

        self.levering.refresh_from_db()
        self.assertEqual(self.levering.status, LeveringStatus.CONCEPT)

    # --- status en idempotentie ---

    def test_opnieuw_bevestigen_leert_en_logt_niet_nog_eens(self) -> None:
        # Opnieuw op een bevestigde levering, en twee klikken tegelijk (verouderd object).
        self._regel()
        tweede = Levering.objects.get(pk=self.levering.pk)
        bevestig_levering(self.levering, actor=self.user)

        with mock.patch("sourcing.services.levering_bevestigen.learn_prijzen") as learn:
            bevestig_levering(self.levering, actor=self.user)
            bevestig_levering(tweede, actor=self.user)

        learn.assert_not_called()
        self.assertEqual(self._logs(), 1)

    def test_geannuleerde_levering_kan_niet(self) -> None:
        self.levering.status = LeveringStatus.GEANNULEERD
        self.levering.save(update_fields=["status"])

        with self.assertRaises(BevestigFout) as ctx:
            bevestig_levering(self.levering, actor=self.user, toch=True, reden="toch maar doen")

        self.assertFalse(ctx.exception.toch_mogelijk)

    # --- tenant-isolatie en querybudget ---

    def test_logregel_hoort_bij_de_tenant_van_de_levering(self) -> None:
        ander = Tenant.objects.create(name="Andere bakkerij", slug="andere-bevestig")
        levering_b = Levering.objects.create(tenant=ander, controle_status=BonControleStatus.ROND)

        bevestig_levering(levering_b, actor=None)

        self.assertEqual(ActivityLog.objects.filter(tenant=self.tenant).count(), 0)
        self.assertEqual(ActivityLog.objects.filter(tenant=ander).count(), 1)
        self.levering.refresh_from_db()
        self.assertEqual(self.levering.status, LeveringStatus.CONCEPT)

    def test_querybudget_hooguit_vier_plus_learn_prijzen(self) -> None:
        self._regel()
        self._regel(ruwe_naam="Speltbloem 25 kg")
        levering = Levering.objects.select_related("tenant").get(pk=self.levering.pk)

        with mock.patch("sourcing.services.levering_bevestigen.learn_prijzen"):
            with CaptureQueriesContext(connection) as ctx:
                bevestig_levering(levering, actor=self.user)

        # Het savepoint van de transactie leest of schrijft geen gegevens.
        queries = [q for q in ctx.captured_queries if "SAVEPOINT" not in q["sql"]]
        self.assertLessEqual(len(queries), 4)
