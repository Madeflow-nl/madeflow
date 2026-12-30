"""De weergave-keuze via de server (klikproef 9 dec 2026, besluit productowner 1a), en het besluit van
9 dec: het receptscherm gaat alleen over het recept. Nx is N keer het recept, per batch en per
stuk gelijk; een product (afwegen, stuksgewicht) doet niet mee."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase
from products.models import Product
from recipes.models import Ingredient, Recipe
from recipes.services.calc.batch_vullen import vul_batch_g
from recipes.services.calc.bereken import Standaardbatch, bereken, scherm_uitkomst
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.productgewicht import kies_hele_batches
from recipes.services.rekenblad import rekenblad
from recipes.services.rekenblad_weergave import (
    Weergave,
    gevraagd,
    met_weergave,
    regels_van,
    takgewicht,
    weergave_van,
)
from recipes.tests.harnas.vormen import bouw_vormen


def _grammen(blad: dict[str, Any]) -> dict[tuple[str, int], float]:
    return {
        (sleutel, i): r["gram"] for sleutel, rs in blad["regels"].items() for i, r in enumerate(rs)
    }


def _getoond(weergave: dict[str, Any]) -> dict[tuple[str, int], float]:
    return {(s, i): g for s, gs in weergave["regels"].items() for i, g in enumerate(gs)}


def _getoonde_regels(blad: dict[str, Any], w: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """De regels van het rekenblad met de grammen van de weergave."""
    return {
        s: [{**r, "gram": w["regels"][s][i]} for i, r in enumerate(rs)]
        for s, rs in blad["regels"].items()
    }


class WeergaveServiceTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vormen = bouw_vormen(self.tenant)
        # Een prijs op elk ingrediënt, zodat de kostprijs van de weergave meetelt.
        Ingredient.objects.filter(tenant=self.tenant).update(cost_per_kg=Decimal("1.20"))

    def _klaar(self, naam: str) -> Recipe:
        recept = self.vormen[naam]
        leg_rekenwijze_vast(recept)
        vul_batch_g(recept)
        recept.refresh_from_db()
        return recept

    def _product(self, recept: Recipe, gewicht: int, naam: str = "Bolletje") -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=naam,
            sku=f"W-{naam}",
            vat_category=self.vat_laag,
            recipe=recept,
            weight_grams=gewicht,
            is_active=True,
        )
        kies_hele_batches(product)
        return product

    def _weergave(self, recept: Recipe, vraag: Weergave) -> tuple[dict[str, Any], dict[str, Any]]:
        with met_weergave(vraag):
            blad = rekenblad(recept)
        self.assertIsNone(gevraagd())  # het blok ruimt de keuze op
        return blad, blad["weergave"]

    def _is_n_keer(self, blad: dict[str, Any], w: dict[str, Any], n: int) -> None:
        """Nx is N keer het recept, eerst geschaald en dan per regel afgerond (VOOR_PO 15):
        elke regel ligt hooguit N keer de afronding van 1x (regel en koppel, 0,01 g) naast N x de
        gram van 1x, en het deeg is de som van wat er getoond wordt."""
        getoond = _getoond(w)
        for plek, gram in _grammen(blad).items():
            verschil = abs(Decimal(str(getoond[plek])) - n * Decimal(str(gram)))
            self.assertLessEqual(verschil, Decimal("0.01") * n, plek)
        self.assertAlmostEqual(w["deeg"], sum(getoond.values()), delta=0.001)

    def test_zonder_keuze_geen_weergave(self) -> None:
        self.assertNotIn("weergave", rekenblad(self._klaar("01_pct")))

    def test_een_keer_is_het_rekenblad(self) -> None:
        recept = self._klaar("53_batch_invoer")
        blad, w = self._weergave(recept, Weergave(keer=1))
        self.assertEqual((w["aantal"], w["gelijk"]), (1, True))
        self.assertEqual(_getoond(w), _grammen(blad))
        self.assertAlmostEqual(w["deeg"], blad["batch"], delta=0.005)

    def test_per_batch_n_keer_de_batch(self) -> None:
        recept = self._klaar("53_batch_invoer")
        blad, w = self._weergave(recept, Weergave(keer=3))
        self.assertEqual((w["aantal"], w["gelijk"]), (3, False))
        self._is_n_keer(blad, w, 3)
        self.assertNotIn("stuks", w)  # geen stuks van een product
        self.assertNotIn("factor", w)  # het scherm rekent niets terug

    def test_per_stuk_met_product_ook_n_keer_het_recept(self) -> None:
        """Besluit 9 dec: geen afwegen of doel van een product in de weergave."""
        recept = self._klaar("01_pct")
        self._product(recept, 75)
        blad, w = self._weergave(recept, Weergave(keer=37))
        self._is_n_keer(blad, w, 37)
        self.assertNotIn("product", w)
        self.assertNotIn("per_stuk", w)

    def test_keer_het_recept_met_koppels_en_kostprijs(self) -> None:
        recept = self._klaar("16_genest")
        blad, w = self._weergave(recept, Weergave(keer=5))
        self._is_n_keer(blad, w, 5)
        regels = _getoonde_regels(blad, w)
        for koppel, waarden in blad["koppel_regels"].items():
            ouder, kind = (int(d) for d in koppel.split("/"))
            self.assertAlmostEqual(
                w["koppel_regels"][koppel], takgewicht(regels, ouder, kind), delta=0.001
            )
            self.assertAlmostEqual(w["koppel_regels"][koppel], 5 * waarden["gram"], delta=0.05 * 5)
        self.assertEqual(Decimal(w["kostprijs"]), 5 * Decimal(blad["kostprijs"]["batch_cost"]))
        self.assertAlmostEqual(
            w["meel"],
            sum(
                r["gram"] for rs in _getoonde_regels(blad, w).values() for r in rs if r["is_flour"]
            ),
            delta=0.001,
        )

    def test_zonder_gewicht_geen_weergave(self) -> None:
        recept = self.vormen["55_zonder_stuksgewicht"]
        _, w = self._weergave(recept, Weergave(keer=10))
        self.assertIsNone(w)

    def test_weergave_van_rechtstreeks_is_die_van_het_rekenblad(self) -> None:
        recept = self._klaar("16_genest")
        _, via_blad = self._weergave(recept, Weergave(keer=7))
        uitkomst = bereken(recept, Standaardbatch())
        op_n = regels_van(scherm_uitkomst(recept, None, 7)[0], True)
        rechtstreeks = weergave_van(
            Weergave(keer=7), basis=(uitkomst, regels_van(uitkomst, True)), op_n=op_n
        )
        self.assertEqual(rechtstreeks, via_blad)
