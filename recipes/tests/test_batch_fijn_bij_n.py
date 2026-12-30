"""batch_g op 0,0001 g, ook bij elke schrijver van de batch (water op 37x, de productowner 9 dec "1a": dezelfde
nauwkeurigheid overal doorgevoerd).

Klikproef 9 dec: op 37x zout typen in Pain de campagne schoof water van 9,349 naar 9,348 kg. Nx
rekent op batch_g x N; een batch die na het typen op 0,01 g werd afgerond, schoof elke andere regel
mee. Per schrijver: typ op 37x één gewicht; alle andere regels blijven op 37x precies staan en het
getypte gewicht staat er zoals getypt.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from recipes.models import Recipe, RecipeComposition
from recipes.services.calc.batch_vullen import vul_batch_g
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.tests.harnas.vormen import koppel, regels
from recipes.tests.test_services_recept_getypt import _Basis, _w

D = Decimal
GRAM = [("Tarwebloem", None, "500"), ("Water", None, "325"), ("Zout", None, "10")]


class _Hulp(_Basis):
    def _recept(self, naam: str, rijen: list[tuple[Any, ...]], **velden: Any) -> Recipe:
        basis: dict[str, Any] = {"input_mode": "gram", "default_quantity": 1}
        r = Recipe.objects.create(tenant=self.tenant, name=naam, **{**basis, **velden})
        regels(r, self.tenant, rijen)
        return r

    def _klaar(self, *recepten: Recipe) -> None:
        for r in recepten:
            leg_rekenwijze_vast(r)
        for r in recepten:
            vul_batch_g(r)
            r.refresh_from_db()

    def _getoond(self, blad: dict[str, Any]) -> dict[tuple[str, int], float]:
        uit = {}
        for sleutel, rs in blad["regels"].items():
            for i, r in enumerate(rs):
                uit[(sleutel, r["regel_id"])] = float(blad["weergave"]["regels"][sleutel][i])
        return uit

    def _typ_op_37(
        self, recept: Recipe, wijziging: dict[str, Any]
    ) -> tuple[dict[tuple[str, int], float], dict[tuple[str, int], float]]:
        voor = self.client.get(f"/recipes/api/recipes/{recept.pk}/rekenblad/?keer=37")
        self.assertEqual(voor.status_code, 200, voor.content)
        na = self.client.post(
            f"/recipes/api/recipes/{recept.pk}/rekenblad/voorbeeld/",
            data=json.dumps({"wijzigingen": [wijziging], "weergave": {"keer": 37}}, default=str),
            content_type="application/json",
        )
        self.assertEqual(na.status_code, 200, na.content)
        return self._getoond(voor.json()), self._getoond(na.json())

    def _regel_id(self, recept: Recipe, naam: str) -> int:
        return int(recept.recipe_ingredients.get(ingredient__name=naam).pk)

    def _alleen_getypt_anders(
        self,
        voor: dict[tuple[str, int], float],
        na: dict[tuple[str, int], float],
        regel_id: int,
        getypt: str,
    ) -> None:
        for (sleutel, rid), gram in voor.items():
            if rid == regel_id:
                self.assertEqual(na[(sleutel, rid)], float(getypt))
            else:
                self.assertEqual(na[(sleutel, rid)], gram, (sleutel, rid))


class BatchFijnBijNTests(_Hulp):
    def test_procentdeeg(self) -> None:
        """a: som.batch_uit."""
        r = self._recept(
            "Pain de campagne",
            [
                ("Tarwebloem", "80", None),
                ("Roggemeel", "20", None),
                ("Water", "60", None),
                ("Zout", "2", None),
            ],
            input_mode="pct",
            final_weight=D("700"),
            production_loss=D("10"),
            bake_loss=D("5"),
        )
        self._klaar(r)
        zout = self._regel_id(r, "Zout")
        for waarde in ("10.9", "11.5"):
            with self.subTest(waarde=waarde):
                voor, na = self._typ_op_37(r, _w("regel", zout, waarde, "g", keer=37))
                self._alleen_getypt_anders(voor, na, zout, waarde)

    def test_gramdeeg_per_stuk_en_per_batch(self) -> None:
        """c: _gram in pas_toe/stuk.py (de batch is de som van de regels)."""
        for per_batch in (False, True):
            with self.subTest(per_batch=per_batch):
                r = self._recept(f"Gramdeeg {per_batch}", GRAM, batch_invoer=per_batch)
                self._klaar(r)
                zout = self._regel_id(r, "Zout")
                voor, na = self._typ_op_37(r, _w("regel", zout, "10.9", "g", keer=37))
                self._alleen_getypt_anders(voor, na, zout, "10.9")

    def test_koppel_in_een_gramdeeg(self) -> None:
        """b: som.gram(totaal) in pas_toe/subrecept.py."""
        kind = self._recept("Poolish", [("Tarwebloem", None, "100"), ("Water", None, "100")])
        r = self._recept("Brood met poolish", GRAM)
        koppel(r, kind, gram="200")
        self._klaar(kind, r)
        comp = RecipeComposition.objects.get(parent_recipe=r, child_recipe=kind)
        voor, na = self._typ_op_37(r, _w("koppel", comp.pk, "7400.9", "g", keer=37))
        eigen = {k: v for k, v in voor.items() if k[0] == f"0/{r.pk}"}
        for k, gram in eigen.items():
            self.assertEqual(na[k], gram, k)
        self.assertAlmostEqual(
            sum(v for k, v in na.items() if k[0] == f"{r.pk}/{kind.pk}"), 7400.9, delta=0.02
        )

    def test_kindregel_in_een_subrecept_zonder_eigen_batch(self) -> None:
        """d: pas_toe/productie.py, de batch van een subrecept uit het koppelgewicht."""
        kind = self._recept(
            "Desem", [("Tarwebloem", "100", None), ("Water", "100", None)], input_mode="pct"
        )
        r = self._recept("Desembrood", GRAM)
        koppel(r, kind, gram="200")
        self._klaar(kind, r)
        Recipe.objects.filter(pk=kind.pk).update(batch_g=None)
        kind.refresh_from_db()
        water = self._regel_id(kind, "Water")
        voor, na = self._typ_op_37(r, _w("kindregel", water, "3700.9", "g", keer=37, kind=kind.pk))
        for k, gram in voor.items():
            if k[0] == f"0/{r.pk}" or (k[1] != water and k[0] == f"{r.pk}/{kind.pk}"):
                self.assertEqual(na[k], gram, k)
        self.assertEqual(na[(f"{r.pk}/{kind.pk}", water)], 3700.9)


class FijneBatchTerugGestuurdTests(_Hulp):
    """Een fijn bewaarde batch (682,1834 g) die het scherm afgerond terugstuurt (682,18: de oude
    invoer, of dezelfde batch nog eens getypt) is geen wijziging; anders schoof elke regel mee,
    net als G8 bij een regel."""

    def test_afgerond_teruggestuurd_is_geen_wijziging(self) -> None:
        from recipes.services.calc.pas_toe.invoer import ProductieIn, wijzigingen_uit_productie
        from recipes.services.calc.pas_toe.productie import lees_vorm
        from recipes.services.calc.pas_toe.stuk import zet_batch
        from recipes.services.calc.pas_toe.vorm import ZetBatch

        fijn_gram = [("Tarwebloem", None, "500"), ("Water", None, "325"), ("Zout", None, "10.2946")]
        for rijen, modus, batch in (
            ([("Tarwebloem", "100", None), ("Water", "60", None)], "pct", D("682.1834")),
            (fijn_gram, "gram", D("835.2946")),
        ):
            with self.subTest(modus=modus):
                r = self._recept(f"Fijn {modus}", rijen, input_mode=modus, final_weight=D("600"))
                self._klaar(r)
                Recipe.objects.filter(pk=r.pk).update(batch_g=batch)
                r.refresh_from_db()
                vorm = lees_vorm(r)
                self.assertEqual(vorm.batch_g, batch)
                afgerond = batch.quantize(D("0.01"))
                self.assertEqual(wijzigingen_uit_productie(vorm, ProductieIn(batch=afgerond)), [])
                self.assertIs(zet_batch(vorm, ZetBatch(afgerond)), vorm)
                self.assertIsNot(zet_batch(vorm, ZetBatch(afgerond + D("0.01"))), vorm)

    def test_aantal_schaalt_de_fijne_batch_exact(self) -> None:
        """c: het aantal wijzigen (productowner 8 dec "alles schaalt mee") schaalt de batch exact, niet
        eerst op 0,01 g."""
        from recipes.services.calc.pas_toe.productie import lees_vorm
        from recipes.services.calc.pas_toe.stuk import zet_aantal
        from recipes.services.calc.pas_toe.vorm import ZetAantal

        r = self._recept(
            "Fijn aantal",
            [("Tarwebloem", "100", None), ("Water", "60", None)],
            input_mode="pct",
            final_weight=D("600"),
        )
        self._klaar(r)
        Recipe.objects.filter(pk=r.pk).update(batch_g=D("682.1834"))
        r.refresh_from_db()
        uit = zet_aantal(lees_vorm(r), ZetAantal(2))
        self.assertEqual(uit.batch_g, D("1364.3668"))  # type: ignore[union-attr]

    def test_detail_geeft_de_batch_op_0_01_g(self) -> None:
        """Naar buiten op 0,01 g, zoals de regels (het detail stuurde '682.1834')."""
        r = self._recept("Fijn detail", GRAM)
        self._klaar(r)
        Recipe.objects.filter(pk=r.pk).update(batch_g=D("682.1834"))
        detail = self.client.get(f"/recipes/api/recipes/{r.pk}/").json()
        self.assertEqual(detail["batch_g"], "682.18")
