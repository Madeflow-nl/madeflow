"""Het basisdeeg van een variant typen: de echte lijst van het scherm, afgespeeld op de server.

Bakkersproef f87a5ff34 (10 dec 2026), "Oranje (bekend, nu ook in een verse variant)": in F87
Rozijnenbrood (basisdeeg 1.850 g + rozijnenweek 360 g) werd 2 kg in het basisdeegveld de hele
batch (basis 1.674 g, week 326 g). Besluit productowner "2a" (10 dec): "Het basisdeeg wordt wat je typt,
de rozijnen blijven staan". Een variant zonder eigen subrecept blijft zoals hij was: daar is het
basisdeegveld de batch.

De lijsten zijn opgenomen uit het scherm (``tests-browser/unit/recipe-variant-basisdeeg-schermlijst.spec.js``,
fixture ``tests-browser/fixtures/schermlijst-variant-basisdeeg.json``). Detail en rekenblad in die
fixture bijwerken: ``UPDATE_SCHERMLIJST=1 python manage.py test recipes.tests.test_variant_basisdeeg_schermlijst``;
daarna de lijst opnieuw opnemen (zie de spec).
"""

from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.conf import settings

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe
from recipes.services.recept_getypt import sla_getypt_op, voorbeeld_getypt
from recipes.services.rekenblad import rekenblad
from recipes.tests.variant_basisdeeg_recepten import bouw
from recipes.views.recipe_read import build_recipe_detail_payload

D = Decimal
FIXTURE = (
    Path(settings.BASE_DIR) / "tests-browser" / "fixtures" / "schermlijst-variant-basisdeeg.json"
)
BIJWERKEN = os.environ.get("UPDATE_SCHERMLIJST") == "1"


def _fixture() -> dict[str, Any]:
    try:
        data: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    return data


def _gram(waarde: Any) -> D:
    return D(str(waarde)).quantize(D("0.01"))


class VariantBasisdeegBasis(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recepten = bouw(self.tenant)
        self.fixture = _fixture()

    def _vers(self, naam: str) -> Recipe:
        recept: Recipe = Recipe.objects.select_related("tenant").get(pk=self.recepten[naam].pk)
        return recept

    def _lijst(self, naam: str) -> list[dict[str, Any]]:
        lijsten = self.fixture.get("lijsten", {})
        if naam not in lijsten:
            self.fail(f"lijst {naam!r} nog niet opgenomen (zie de kop)")
        return [dict(w) for w in lijsten[naam]["wijzigingen"]]

    @staticmethod
    def _stand(blad: dict[str, Any], recept: Recipe) -> dict[str, D]:
        """Batch, basisdeeg en de rozijnenweek (0 zonder week) zoals het rekenblad ze geeft."""
        uit = {"batch": _gram(blad["batch"]), "basis": D("0.00"), "week": D("0.00")}
        for sleutel, koppel in blad["koppel_regels"].items():
            ouder, kind = sleutel.split("/")[-2:]
            if int(ouder) != recept.pk:
                continue
            naam = Recipe.objects.get(pk=int(kind)).name
            uit["basis" if naam.startswith("VB basisdeeg") else "week"] = _gram(koppel["gram"])
        return uit

    def _bewaar(self, naam: str, lijst: list[dict[str, Any]], *, in_proef: bool = False) -> Recipe:
        vers = self._vers(naam)
        sla_getypt_op(
            vers, self.tenant, lijst, loaded_updated_at=vers.updated_at, in_proef=in_proef
        )
        return self._vers(naam)


class FixtureTests(VariantBasisdeegBasis):
    def test_bijwerken_of_overslaan(self) -> None:
        """Schrijft detail en rekenblad naar de fixture als UPDATE_SCHERMLIJST=1 staat."""
        if not BIJWERKEN:
            self.skipTest("alleen met UPDATE_SCHERMLIJST=1")
        fixture = self.fixture
        fixture.setdefault("lijsten", {})
        fixture["recepten"] = {
            naam: {
                "detail": build_recipe_detail_payload(recept, self.tenant),
                "rekenblad": json.loads(json.dumps(rekenblad(recept), default=str)),
            }
            for naam, recept in self.recepten.items()
        }
        regels = [
            f"    {json.dumps(k)}: {json.dumps(v, ensure_ascii=False, sort_keys=True, default=str)}"
            for k, v in sorted(fixture["lijsten"].items())
        ]
        recepten = [
            f"    {json.dumps(k)}: {json.dumps(v, ensure_ascii=False, sort_keys=True, default=str)}"
            for k, v in sorted(fixture["recepten"].items())
        ]
        FIXTURE.write_text(
            '{\n  "lijsten": {\n'
            + ",\n".join(regels)
            + '\n  },\n  "recepten": {\n'
            + ",\n".join(recepten)
            + "\n  }\n}\n",
            encoding="utf-8",
        )

    def test_de_beginstand(self) -> None:
        met = self._vers("met_week")
        self.assertEqual(
            self._stand(rekenblad(met), met),
            {"batch": D("2030.00"), "basis": D("1670.00"), "week": D("360.00")},
        )
        zonder = self._vers("zonder_week")
        self.assertEqual(self._stand(rekenblad(zonder), zonder)["batch"], D("1670.00"))


class MetWeekTests(VariantBasisdeegBasis):
    """Besluit 2a: het basisdeeg wordt wat je typt, de week blijft, de batch groeit.

    Bewaard: batch exact 2.360 g, week 30,06 % van het nieuwe meel = 360 g. Het rekenblad toont
    het basisdeeg precies (2.000,00; sinds 10 dec "2a" neemt het basisdeeg het afrondingsrestje op,
    zie ``AfrondingTests``); de tolerantie van 0,01 g hieronder is dus ruimer dan nodig.
    """

    def _klopt(self, blad: dict[str, Any], recept: Recipe, batch: str, basis: str) -> None:
        stand = self._stand(blad, recept)
        self.assertEqual(stand["week"], D("360.00"))
        self.assertLessEqual(abs(stand["basis"] - D(basis)), D("0.01"), stand)
        self.assertLessEqual(abs(stand["batch"] - D(batch)), D("0.01"), stand)

    def test_live_bewaard(self) -> None:
        recept = self._bewaar("met_week", self._lijst("met_week_2000"))
        self.assertEqual(recept.batch_g, D("2360"))
        self._klopt(rekenblad(recept), recept, "2360", "2000")

    def test_live_voorbeeld_is_wat_bewaard_wordt(self) -> None:
        recept = self._vers("met_week")
        blad = voorbeeld_getypt(recept, self.tenant, self._lijst("met_week_2000"))
        bewaard = self._bewaar("met_week", self._lijst("met_week_2000"))
        self.assertEqual(self._stand(blad, recept), self._stand(rekenblad(bewaard), bewaard))

    def test_proef_voorbeeld(self) -> None:
        recept = self._vers("met_week")
        blad = voorbeeld_getypt(recept, self.tenant, self._lijst("met_week_2000"), in_proef=True)
        self._klopt(blad, recept, "2360", "2000")

    def test_proef_bewaard(self) -> None:
        recept = self._bewaar("met_week", self._lijst("met_week_2000"), in_proef=True)
        self.assertEqual(recept.batch_g, D("2360"))
        self._klopt(rekenblad(recept), recept, "2360", "2000")

    def test_daarna_kleiner_typen(self) -> None:
        """Ook omlaag: 1.500 g basisdeeg, week 360 g, batch 1.860 g."""
        lijst = self._lijst("met_week_2000")
        lijst[-1]["waarde"] = 1500
        recept = self._bewaar("met_week", lijst)
        self.assertEqual(recept.batch_g, D("1860"))
        self._klopt(rekenblad(recept), recept, "1860", "1500")


class ZonderWeekTests(VariantBasisdeegBasis):
    """Regressie: zonder eigen subrecept is het basisdeegveld de batch, zoals in de proef groen.
    Het scherm stuurt nu ``basisdeeg``; de uitkomst moet precies die van ``batch`` zijn (de lijst
    van vóór de fix). Het rekenblad toont daar 1.999,99 bij een bewaarde batch van 2.000 (rest
    166,9998 %, de motor; bestaand, niet van deze fix)."""

    OUD = [{"veld": "batch", "sleutel": "", "waarde": 2000, "eenheid": "g"}]

    def _tweeling(self) -> Recipe:
        return bouw(self.tenant, " (oud)")["zonder_week"]

    def _vergelijk(self, *, in_proef: bool) -> None:
        nieuw = self._bewaar("zonder_week", self._lijst("zonder_week_2000"), in_proef=in_proef)
        oud = self._tweeling()
        sla_getypt_op(
            oud, self.tenant, self.OUD, loaded_updated_at=oud.updated_at, in_proef=in_proef
        )
        oud.refresh_from_db()
        self.assertEqual(nieuw.batch_g, D("2000"))
        self.assertEqual(
            (nieuw.batch_g, nieuw.rekenwijze, nieuw.final_weight, nieuw.default_quantity),
            (oud.batch_g, oud.rekenwijze, oud.final_weight, oud.default_quantity),
        )
        blad_nieuw, blad_oud = rekenblad(nieuw), rekenblad(oud)
        self.assertEqual(blad_nieuw["batch"], blad_oud["batch"])
        self.assertEqual(
            [r["gram"] for r in blad_nieuw["regels"][f"0/{nieuw.pk}"]],
            [r["gram"] for r in blad_oud["regels"][f"0/{oud.pk}"]],
        )

    def test_live_gelijk_aan_batch(self) -> None:
        self._vergelijk(in_proef=False)

    def test_proef_gelijk_aan_batch(self) -> None:
        self._vergelijk(in_proef=True)

    def test_voorbeeld_gelijk_aan_batch(self) -> None:
        recept = self._vers("zonder_week")
        nieuw = voorbeeld_getypt(recept, self.tenant, self._lijst("zonder_week_2000"))
        oud = voorbeeld_getypt(recept, self.tenant, self.OUD)
        self.assertEqual(self._stand(nieuw, recept), self._stand(oud, recept))


class AfrondingTests(VariantBasisdeegBasis):
    """Besluit productowner 10 dec 2026, "2a": het rekenblad toont de batch en het basisdeeg precies als
    het doel (2.000,00), niet 1.999,99 door elke regel los af te ronden."""

    def test_zonder_week_toont_precies_de_batch(self) -> None:
        recept = self._bewaar("zonder_week", self._lijst("zonder_week_2000"))
        blad = rekenblad(recept)
        self.assertEqual(blad["batch"], 2000.0)
        self.assertEqual(blad["kop"]["deeg"], 2000.0)
        self.assertEqual(self._stand(blad, recept)["batch"], D("2000.00"))
        self.assertEqual(self._stand(blad, recept)["basis"], D("2000.00"))

    def test_met_week_toont_basisdeeg_precies(self) -> None:
        recept = self._bewaar("met_week", self._lijst("met_week_2000"))
        stand = self._stand(rekenblad(recept), recept)
        self.assertEqual(
            (stand["basis"], stand["week"], stand["batch"]),
            (D("2000.00"), D("360.00"), D("2360.00")),
        )

    def test_een_echt_verschil_wordt_niet_weggepoetst(self) -> None:
        """Alleen een restje binnen de afronding (0,005 g per regel) schuift mee."""
        from recipes.services.rekenblad import _afrondingsrest

        regels = {"0/1": [{"gram": 100.0}, {"gram": 200.0}]}
        self.assertEqual(_afrondingsrest(regels, 300.01, True), 0.01)
        self.assertEqual(_afrondingsrest(regels, 305.0, True), 0.0)
        self.assertEqual(_afrondingsrest(regels, 300.01, False), 0.0)
