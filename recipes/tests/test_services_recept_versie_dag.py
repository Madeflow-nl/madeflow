"""Tests voor de versie die op een bakdag geldt (ADR-0023, COMMIT_B6)."""

from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.test_base import FrozenTimeMixin
from recipes.models import Recipe
from recipes.models_versie import RecipeVersion
from recipes.services.calc.stand import NietEenduidig
from recipes.services.recept_in_gebruik import neem_in_gebruik
from recipes.services.recept_proef import bewaar_proef, gooi_proef_weg, maak_proef
from recipes.services.recept_versie_dag import (
    Versiestand,
    geplande_versies_voor,
    reken_met_versies,
    versiestand_van,
)
from recipes.tests.test_services_recept_subrecept import SubreceptBasis
from recipes.tests.test_services_recept_versie import VersieBasis


class VersieOpDagTests(FrozenTimeMixin, VersieBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        self.ingang = timezone.localdate() + timedelta(days=5)
        # gepland voor het SUBRECEPT: telt mee via de koppeling van het brood
        self.proef = maak_proef(self.desem, "langer")
        self.proef.snapshot["recept"]["notes"] = "gepland"
        self.proef.save()
        neem_in_gebruik(self.proef, self.ingang)

    def test_toepassen_gemengd_en_ervoor(self) -> None:
        dag = self.ingang
        self.assertEqual(
            geplande_versies_voor(self.tenant, [self.brood.pk], [dag]), ([self.proef], [])
        )
        self.assertEqual(
            geplande_versies_voor(self.tenant, [self.brood.pk], [dag - timedelta(days=1), dag]),
            ([], [self.proef]),
        )
        self.assertEqual(
            geplande_versies_voor(self.tenant, [self.brood.pk], [dag - timedelta(days=1)]), ([], [])
        )

    def test_schakelaar_uit_of_andere_bakkerij_geeft_niets(self) -> None:
        self.assertEqual(
            geplande_versies_voor(self.other_tenant, [self.brood.pk], [self.ingang]), ([], [])
        )
        self.tenant.receptversies_aan = False
        self.assertEqual(
            geplande_versies_voor(self.tenant, [self.brood.pk], [self.ingang]), ([], [])
        )

    def test_niet_eenduidig_deeg_rekent_op_de_oude_weg_en_laat_de_database_met_rust(self) -> None:
        """Een leeg deeg is niet eenduidig (tot R7c, eigenaar R7c): de versie staat dan binnen een
        teruggedraaide transactie in de tabellen, zoals vóór R14c."""

        def notitie(stand: Versiestand | None) -> str:
            assert stand is not None and stand.teruggedraaid
            return Recipe.objects.get(pk=self.desem.pk).notes

        with self.assertRaises(NietEenduidig):
            versiestand_van([self.proef])
        self.assertEqual(reken_met_versies([self.proef], notitie), "gepland")
        self.assertEqual(Recipe.objects.get(pk=self.desem.pk).notes, "")
        self.assertEqual(reken_met_versies([], lambda s: s), None)

    def test_kapotte_versie_rekent_met_de_huidige_en_meldt_het(self) -> None:
        gemeld: list[list[RecipeVersion]] = []
        with mock.patch(
            "recipes.services.recept_versie_dag.stand_uit_snapshot",
            side_effect=RuntimeError("stuk"),
        ):
            uit = reken_met_versies([self.proef], lambda s: s, gemeld.append)
        self.assertIsNone(uit)
        self.assertEqual(gemeld, [[self.proef]])


class VersiestandTests(SubreceptBasis):
    """Kindproeven als stand: "alle" overal, "eigen" alleen onder het hoofdrecept (R14c)."""

    def _gepland(self, keuze: str) -> RecipeVersion:
        proef = maak_proef(self.brood, f"desem {keuze}")
        bewaar_proef(proef, self._structuur("550"), subrecept_keuzes={self.desem.pk: keuze})
        return proef

    def test_alle_geldt_overal_eigen_alleen_onder_het_hoofdrecept(self) -> None:
        alle = versiestand_van([self._gepland("alle")])
        self.assertIsNone(alle.standen[self.desem.pk].alleen_onder)
        self.assertEqual(alle.eigen, {})
        gooi_proef_weg(self.brood.versions.get(status="proef"))
        eigen = versiestand_van([self._gepland("eigen")])
        self.assertEqual(eigen.standen[self.desem.pk].alleen_onder, self.brood.pk)
        self.assertEqual(eigen.eigen, {self.brood.pk: {self.desem.pk: "V-desem (V-brood)"}})

    def test_rekenen_met_de_versie_schrijft_niets(self) -> None:
        proef = self._gepland("alle")
        with CaptureQueriesContext(connection) as queries:
            stand = reken_met_versies([proef], lambda s: s)
        self.assertEqual(_schrijvend(queries), [])
        assert stand is not None
        self.assertFalse(stand.teruggedraaid)
        self.assertIn(self.desem.pk, stand.standen)

    def test_een_stand_van_een_andere_bakkerij_rekent_niet(self) -> None:
        """Misbruik: de standen van een versie gaan nooit over de bakkerij heen (ADR-0008)."""
        from django.core.exceptions import ValidationError

        from recipes.services.calc.bereken import Standaardbatch, bereken

        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="V-vreemd")
        stand = versiestand_van([self._gepland("alle")]).standen[self.desem.pk]
        with self.assertRaises(ValidationError):
            bereken(vreemd, Standaardbatch(), {self.desem.pk: stand})


def _schrijvend(queries: CaptureQueriesContext) -> list[str]:
    return [
        q["sql"]
        for q in queries.captured_queries
        if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE", "SAVEPOINT"))
    ]
