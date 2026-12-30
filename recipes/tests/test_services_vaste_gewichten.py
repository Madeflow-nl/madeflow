"""Vaste gewichten omrekenen naar wat productie nu afweegt (ADR-0027, besluit productowner 5 dec, 1a).

Bij opslaan wordt een vast gewicht in een procentdeeg een percentage van het meel dat productie
afweegt; het totaal blijft wat het recept zegt. Een variant op een basisdeeg houdt elke gram.
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe, RecipeComposition
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.calc.vaste_gewichten import productiestand, vul_vaste_gewichten
from recipes.services.rekenblad import rekenblad
from recipes.services.rekenwijze_overzicht import herstel
from recipes.tests.harnas.hulp import productie, staat
from recipes.tests.harnas.vormen import bouw_vormen
from recipes.tests.test_services_opslag_ongewijzigd import invoer

D = Decimal


class VasteGewichtenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vormen = bouw_vormen(self.tenant)
        for recept in Recipe.objects.filter(tenant=self.tenant):
            leg_rekenwijze_vast(recept)

    def _vorm(self, naam: str) -> Recipe:
        recept = self.vormen[naam]
        recept.refresh_from_db()
        return recept

    def test_variant_met_procentregel_en_gramregel_krijgt_weer_deeg(self) -> None:
        # Productie rekende dit fout: het hele deeg werd rozijnen (25%) en het basisdeeg 0 g.
        recept = self._vorm("34_variant_pct_en_gram")
        doel = rekenblad(recept)["doel"]

        herstel(recept)

        recept.refresh_from_db()
        self.assertEqual(recept.rekenwijze, "pct")
        na = productie(recept)
        self.assertAlmostEqual(na["Zaden"], 40.0, delta=0.05)
        self.assertGreater(na["Tarwebloem"], 0)
        self.assertAlmostEqual(na["Rozijnen"] / na["Tarwebloem"], 0.25, delta=0.001)
        self.assertAlmostEqual(sum(na.values()), doel, delta=0.5)

    def test_zonder_meel_om_tegen_te_rekenen_verandert_er_niets(self) -> None:
        recept = self._vorm("21_liberte_met_pct")
        regels, koppels = invoer(recept)
        voor = [(k.percentage, k.amount_grams) for k in koppels]
        vul_vaste_gewichten(recept, regels, koppels, None)
        self.assertEqual([(k.percentage, k.amount_grams) for k in koppels], voor)

    def test_een_eenduidig_recept_blijft_onaangeroerd(self) -> None:
        for naam in ("01_pct", "03_gram_zonder_pct"):
            with self.subTest(naam):
                recept = self._vorm(naam)
                regels, koppels = invoer(recept)
                voor = staat(recept)
                vul_vaste_gewichten(recept, regels, koppels, D("500"))
                self.assertEqual(
                    [(r.percentage, r.amount_grams) for r in regels],
                    [(r.percentage, r.amount_grams) for r in invoer(recept)[0]],
                )
                self.assertEqual(staat(recept), voor)

    def test_een_getypt_gewicht_gaat_tegen_het_meegestuurde_meel(self) -> None:
        recept = self._vorm("11_voordeeg_gram_hoofd")
        regels, koppels = invoer(recept)
        koppels[0].amount_grams = D("200")
        vul_vaste_gewichten(recept, regels, koppels, D("500"))
        self.assertIsNone(koppels[0].percentage)  # de gewone afleiding doet dit, op 500 g

    def test_productiestand_van_een_variant_rekent_tegen_het_meel_van_het_basisdeeg(self) -> None:
        recept = self._vorm("33_variant_gram")
        stand = productiestand(recept)
        assert stand is not None
        basisdeeg = RecipeComposition.objects.get(parent_recipe=recept, role="basisdeeg")
        meel = sum(
            gram
            for sleutel, regels in rekenblad(recept)["regels"].items()
            if sleutel == f"{recept.pk}/{basisdeeg.child_recipe_id}"
            for gram in (r["gram"] for r in regels if r["is_flour"])
        )
        assert stand.basis is not None
        self.assertAlmostEqual(float(stand.basis), meel, delta=0.01)
