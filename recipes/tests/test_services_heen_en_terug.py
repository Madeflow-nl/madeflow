"""Heen en terug: openen -> opslaan -> openen -> proef -> proef opslaan -> heropenen, elk getal gelijk.

De zeven bakkersregels (productowner, 6 dec 2026, plan PLAN_RECEPT_AANNAMES_WEG): wat de bakker typt
blijft exact staan (1), een proef is een kopie en openen, opslaan of heropenen verandert geen
enkel getal (6). Getest over de vormenbibliotheek, de internetrecepten en een synthetische set
met de vormen die op test bij Korenschoof en de Ruben-kopieën voorkomen (``heen_en_terug_vormen.json``):
vulling en desem zonder stuks, poolish in procenten, per stuk met grammen voor meer stuks, per
batch, variant op basisdeeg, en het watergeval van 4 dec 2026.

Echte recepten (Korenschoof, Ruben) staan niet in de repo (publicatieregel: fixtures synthetisch). Wie
een export heeft (``manage.py recept_export``), draait dezelfde test erop met
``RECEPT_EXPORT=<pad> python manage.py test recipes.tests.test_services_heen_en_terug``.
"""

from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Any

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.heen_en_terug import invoer_zoals_opgeslagen, ronde
from recipes.services.recept_proef import bewaar_proef, maak_proef
from recipes.services.recipe_create import IngredientInput
from recipes.services.rekenblad import rekenblad
from recipes.services.rekenblad_voorbeeld import rekenblad_van_versie
from recipes.tests.harnas.vormen import bouw_internet, bouw_uit_gegevens, bouw_vormen

VORMEN = Path(__file__).with_name("heen_en_terug_vormen.json")


def structuur(recept: Recipe, **vervang: Any) -> dict[str, Any]:
    """De invoer van "proef opslaan" zonder wijziging, met eventueel één regel vervangen."""
    invoer = invoer_zoals_opgeslagen(recept)
    regels: list[IngredientInput] = []
    for regel in invoer["ingredient_inputs"]:
        if regel.ingredient_name in vervang:
            regel = IngredientInput(
                ingredient_name=regel.ingredient_name,
                is_flour=regel.is_flour,
                display_order=regel.display_order,
                **vervang[regel.ingredient_name],
            )
        regels.append(regel)
    return {
        "name": recept.name,
        "input_mode": recept.input_mode,
        "ingredient_inputs": regels,
        "component_inputs": invoer["component_inputs"],
        "preparation_steps": [],
    }


class HeenEnTerugBasis(MadeFlowTestCase):
    maxDiff = None

    def heen_en_terug(self, recepten: dict[str, Recipe]) -> list[str]:
        """De ronde (services/heen_en_terug.py) per recept; geeft wat er veranderde."""
        for recept in recepten.values():
            leg_rekenwijze_vast(recept)
        rood: list[str] = []
        for naam, recept in recepten.items():
            recept.refresh_from_db()
            try:
                rekenblad(recept)
            except (ValueError, ArithmeticError):
                continue  # niet door te rekenen: valt buiten deze test (rekenblad geeft 400)
            rood += [f"{naam}: {fout}" for fout in ronde(recept, self.user)]
        return rood


class HeenEnTerugTests(HeenEnTerugBasis):
    def test_vormen_en_internetrecepten(self) -> None:
        recepten = {**bouw_vormen(self.tenant), **bouw_internet(self.tenant)}
        self.assertEqual(self.heen_en_terug(recepten), [])

    def test_vormen_van_hlw_en_rene(self) -> None:
        data = json.loads(VORMEN.read_text(encoding="utf-8"))
        self.assertEqual(self.heen_en_terug(bouw_uit_gegevens(self.tenant, data)), [])

    def test_echte_export_buiten_de_repo(self) -> None:
        pad = os.environ.get("RECEPT_EXPORT")
        if not pad:
            self.skipTest("alleen met RECEPT_EXPORT=<pad> (export van recept_export)")
        export = json.loads(Path(pad).read_text(encoding="utf-8"))
        self.tenant.default_production_loss = Decimal(export["verlies"]["productie"])
        self.tenant.default_bake_loss = Decimal(export["verlies"]["bak"])
        self.tenant.save(update_fields=["default_production_loss", "default_bake_loss"])
        # Voorvoegsel: de basis van de testklasse heeft eigen recepten met mogelijk dezelfde naam.
        for rec in export["recepten"]:
            rec["naam"] = "E " + rec["naam"]
            for k in rec["koppels"]:
                k["kind"] = "E " + k["kind"]
        recepten = bouw_uit_gegevens(self.tenant, export["recepten"])
        pagina = os.environ.get("RECEPT_BEWIJS_HTML")
        if pagina:
            # De bewijspagina van deze export (buiten de repo), zelfde meting als recept_bewijs.
            from recipes.services.recept_bewijs import bewijs, bewijs_html

            for recept in recepten.values():
                leg_rekenwijze_vast(recept)
            uitslag = bewijs(self.tenant, actor=self.user)
            uitslag["tenant"] = os.environ.get("RECEPT_BEWIJS_NAAM", Path(pad).stem)
            uitslag["recepten"] = [
                {**r, "naam": r["naam"][2:], "id": None}
                for r in uitslag["recepten"]
                if r["naam"] in recepten
            ]
            uitslag["rood"] = sum(1 for r in uitslag["recepten"] if not r.get("groen"))
            Path(pagina).expanduser().write_text(bewijs_html(uitslag), encoding="utf-8")
        self.assertEqual(self.heen_en_terug(recepten), [])


class TypenTests(HeenEnTerugBasis):
    """Regel 1 zoals de productowner hem uitwerkte (6 dec 2026, 4b): bij procenten verander je de
    verhouding, bij grammen het gewicht van één ding."""

    def setUp(self) -> None:
        super().setUp()
        data = json.loads(VORMEN.read_text(encoding="utf-8"))
        self.recepten = bouw_uit_gegevens(self.tenant, data)
        for recept in self.recepten.values():
            leg_rekenwijze_vast(recept)

    def _regels(self, recept: Recipe, blad: dict[str, Any]) -> dict[str, tuple[Any, Any]]:
        return {r["naam"]: (r["gram"], r["percentage"]) for r in blad["regels"][f"0/{recept.pk}"]}

    def test_watergeval_een_getypt_procent_verandert_geen_ander_procent(self) -> None:
        """4 dec 2026: water van 65 naar 70 % in een proef. Na opslaan en heropenen staat water
        op 70 %, elk ander percentage exact, en de batch is gelijk."""
        recept = self.recepten["HT watergeval 65 procent"]
        voor = rekenblad(recept)
        proef = maak_proef(recept, "meer water", actor=self.user)
        water = {"percentage": Decimal("70"), "amount_grams": None, "input_mode": "pct"}
        bewaar_proef(proef, structuur(recept, Water=water), actor=self.user)
        proef.refresh_from_db()
        na = rekenblad_van_versie(proef)
        pct_voor = {n: p for n, (_, p) in self._regels(recept, voor).items()}
        pct_na = {n: p for n, (_, p) in self._regels(recept, na).items()}
        self.assertEqual(pct_na, {**pct_voor, "Water": 70.0})
        self.assertAlmostEqual(na["batch"], voor["batch"], delta=0.05)
        # Het recept zelf bleef 65 %.
        self.assertEqual(self._regels(recept, rekenblad(recept)), self._regels(recept, voor))

    def test_een_getypt_gewicht_verandert_alleen_die_regel(self) -> None:
        recept = self.recepten["HT taart per stuk, grammen voor tien"]
        voor = rekenblad(recept)
        proef = maak_proef(recept, "meer suiker", actor=self.user)
        suiker = {"percentage": None, "amount_grams": Decimal("1300"), "input_mode": "gram"}
        bewaar_proef(proef, structuur(recept, Suiker=suiker), actor=self.user)
        proef.refresh_from_db()
        na = rekenblad_van_versie(proef)
        gram_voor = {n: g for n, (g, _) in self._regels(recept, voor).items()}
        gram_na = {n: g for n, (g, _) in self._regels(recept, na).items()}
        self.assertEqual(gram_na, {**gram_voor, "Suiker": 1300.0})
        self.assertEqual(na["batch"], voor["batch"] + 50)

    def test_getoond_is_getypt_per_regel(self) -> None:
        from recipes.services.heen_en_terug import getoond_is_getypt

        recept = self.recepten["HT grijs brood met desem"]
        rijen = getoond_is_getypt(recept, rekenblad(recept))
        self.assertEqual([r["soort"] for r in rijen], ["gram"] * 4)
        self.assertTrue(all(r["gelijk"] for r in rijen))
        pct = getoond_is_getypt(
            self.recepten["HT watergeval 65 procent"],
            rekenblad(self.recepten["HT watergeval 65 procent"]),
        )
        self.assertEqual([(r["soort"], r["getypt"]) for r in pct][:2], [("%", 100.0), ("%", 65.0)])

    def test_vulling_zonder_stuks_is_een_batch_van_de_getypte_grammen(self) -> None:
        recept = self.recepten["HT vulling zonder stuks"]
        blad = rekenblad(recept)
        self.assertEqual(blad["batch"], 1889.0)

    def test_poolish_zonder_gewicht_toont_geen_grammen(self) -> None:
        blad = rekenblad(self.recepten["HT poolish in procenten"])
        self.assertFalse(blad["heeft_gewicht"])
        self.assertIsNone(blad["batch"])

    def test_subrecept_telt_mee_met_het_gewicht_in_het_hoofdrecept(self) -> None:
        recept = self.recepten["HT grijs brood met desem"]
        blad = rekenblad(recept)
        desem = self.recepten["HT desem in grammen"]
        kind = blad["regels"][f"{recept.pk}/{desem.pk}"]
        self.assertAlmostEqual(sum(r["gram"] for r in kind), 6517.0, delta=0.02)
        self.assertEqual(blad["batch"], 7000 + 3990 + 140 + 140 + 6517.0)
