"""Golden-testset voor de recepten-kennisbank (COMMIT_9): de regressie-suite die de moat bewaakt.

Vier scenario's uit een ontworpen JSON-corpus, deterministisch (gemockte Claude-client,
geen echte API). Elk bewaakt een pijplijn-eigenschap tegen een toekomstige breuk:

- ciabatta: child-meel rolt op in de totale bloem (de gedeelde calc, ~30% voorgefermenteerd).
- gedeelde child: een desem in twee broden = 1 definitie, niet gedupliceerd.
- dubbele nesting: een voordeeg in een voordeeg (depth-2) + rol-mix (inclusie).
- vuile aanlevering: kg/l/el/kop/snufje normaliseert zonder crash, niet-meetbaar -> onzeker.
- cereal soaker: expliciet '(soaker)'-gelabelde rijen worden deterministisch één Soaker-
  component (zaden + weekvocht samen), zonder de bloem-basis van het hoofddeeg te breken.
- cereal desem: een desem genest ÍN de voordeeg (grandchild) rolt z'n bloem omhoog door de
  hele boom; plat aan het hoofddeeg (leaven-ingredient) telt die bloem niet mee.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

from django.contrib.auth.models import User
from django.test import SimpleTestCase

from core.test_base import TwoTenantTestCase
from recipes.models import Recipe
from recipes.models_import import RecipeImport
from recipes.services.recipe_import import review_calc
from recipes.services.recipe_import.confirm import confirm_import
from recipes.services.recipe_import.ingest import NormalizedInput
from recipes.services.recipe_import.match import (
    dedup_children,
    enrich,
    group_soakers,
    normalize_name,
)
from recipes.services.recipe_import.parse import parse
from recipes.tests.stuk_van_het_recept import per_stuk

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "recepten_import" / "kennisbank"
LOG = "recipes.services.recipe_import.confirm.log_activity"


def _load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / name).read_text())
    return data


class _FakeClient:
    def __init__(self, response: dict[str, Any]) -> None:
        self._response = response

    def extract(self, content: list[dict[str, Any]]) -> dict[str, Any]:
        return self._response


def _parse(fixture: dict[str, Any]) -> Any:
    return parse(NormalizedInput(kind="excel", payload="x"), client=_FakeClient(fixture))


class DirtyUnitsTests(SimpleTestCase):
    """vuil_oma: de parse-laag mag niet crashen of de bloem-basis breken op vuile eenheden."""

    def test_vuile_aanlevering_normaliseert_zonder_crash(self) -> None:
        result = _parse(_load("vuil_oma.json"))
        ings = {i.ingredient_name: i for i in result.recipes[0].ingredients}
        self.assertEqual(ings["Bloem"].amount_grams, 3000)  # 3 kg, exact
        self.assertEqual(ings["Water"].amount_grams, 1800)  # 1,8 l, exact
        self.assertEqual(ings["Zout"].amount_grams, 30)  # 2 el = ruwe schatting
        self.assertEqual(ings["Zout"].confidence, "onzeker")
        self.assertIsNone(ings["Honing"].amount_grams)  # "kop" -> niet meetbaar
        self.assertEqual(ings["Honing"].confidence, "onzeker")
        self.assertIsNone(ings["Kruiden"].amount_grams)  # "snufje" -> niet meetbaar
        # De bloem-basis blijft intact: de bloem is herkend ondanks de vuile rest.
        self.assertTrue(ings["Bloem"].is_flour)


class SharedChildTests(SimpleTestCase):
    """gedeelde_child: dezelfde desem in twee broden -> 1 child-definitie, 2 koppelingen."""

    def test_gedeelde_desem_een_definitie(self) -> None:
        enriched = enrich(_parse(_load("gedeelde_child.json")))
        moeders = [c for c in enriched.children if c.normalized == "desemmoeder"]
        self.assertEqual(len(moeders), 1)  # niet gedupliceerd
        self.assertEqual(moeders[0].link_count, 2)  # in beide broden gebruikt
        self.assertTrue(moeders[0].defined)


class SoakerGroupingTests(SimpleTestCase):
    """cereal_soaker: expliciet '(soaker)'-gelabelde rijen worden deterministisch één Soaker."""

    def test_gelabelde_soaker_wordt_een_component(self) -> None:
        grouped = group_soakers(_parse(_load("cereal_soaker.json")))

        soakers = [c for c in grouped.components if normalize_name(c.name) == "soaker"]
        self.assertEqual(len(soakers), 1)  # precies één Soaker-component
        soaker = soakers[0]
        self.assertEqual(soaker.name, "Soaker")  # schone naam (geen suffix)
        self.assertEqual(soaker.role, "voorbereiding")

        # Zaden + het weekvocht zitten SAMEN in de soaker (7 rijen), namen gestript.
        names = [i.ingredient_name for i in soaker.ingredients]
        self.assertEqual(len(names), 7)
        self.assertIn("Lijnzaad", names)  # '(soaker)'-suffix weg
        self.assertIn("Weekwater", names)
        self.assertFalse(any("(soaker)" in n.lower() for n in names))
        # Het weekvocht verhuisde mee als vocht (niet als los hoofddeeg-vocht).
        weekwater = next(i for i in soaker.ingredients if i.ingredient_name == "Weekwater")
        self.assertEqual(weekwater.role, "liquid")
        self.assertEqual(weekwater.amount_grams, 2040)

    def test_hoofddeeg_blijft_intact_en_link_resolvet(self) -> None:
        grouped = group_soakers(_parse(_load("cereal_soaker.json")))
        hoofd = grouped.recipes[0]

        # Misbruik-scenario: de bloem-basis + het hoofddeeg-vocht blijven staan; alleen
        # de getagde soaker-rijen verhuisden (de zaden zijn geen bloem).
        self.assertFalse(any("(soaker)" in i.ingredient_name.lower() for i in hoofd.ingredients))
        flour = [i for i in hoofd.ingredients if i.is_flour]
        self.assertEqual(len(flour), 2)  # beide Tarwebloem-rijen intact
        water = [i for i in hoofd.ingredients if i.role == "liquid"]
        self.assertEqual(len(water), 2)  # het hoofddeeg-vocht (H20) bleef in het hoofddeeg

        # Stille-link-drop-tripwire: de soaker-link MOET resolven naar een echte child,
        # niet alleen "parse gaf iets terug".
        self.assertTrue(any(normalize_name(li.child_name) == "soaker" for li in hoofd.components))
        children, _flags = dedup_children(grouped)
        soaker_child = next(c for c in children if c.normalized == "soaker")
        self.assertTrue(soaker_child.defined)  # de component bestaat echt (geen dangling link)

    def test_zonder_label_blijft_plat_prompt_route(self) -> None:
        # Echte bakkers labelen niet altijd '(soaker)'. De deterministische vangnet vuurt
        # dan bewust NIET (geen gok); die ongelabelde gevallen leunen op de prompt (sectie 3),
        # die niet deterministisch testbaar is - de eigenaar verifieert dat post-commit op de
        # feature-server. Deze (bewust zwakkere) assertie pint dat gedrag: geen label = plat.
        raw = _load("cereal_soaker.json")
        for ing in raw["recipes"][0]["ingredients"]:
            ing["ingredient_name"] = ing["ingredient_name"].replace(" (soaker)", "")
            ing["source_text"] = ing["source_text"].replace(" (soaker)", "")
        grouped = group_soakers(_parse(raw))
        self.assertEqual(grouped.components, [])  # geen Soaker-component gevormd
        self.assertEqual(len(grouped.recipes[0].ingredients), 13)  # alle rijen bleven plat


class DesemGrandchildTests(SimpleTestCase):
    """cereal_desem: een desem genest ÍN de voordeeg (grandchild) rolt z'n bloem omhoog."""

    @staticmethod
    def _compute(raw: dict[str, Any]) -> dict[str, Any]:
        children = {c["name"]: c for c in raw["components"]}
        return review_calc.compute(raw["recipes"][0], children)

    def test_geneste_desem_rolt_bloem_omhoog_en_link_resolvet(self) -> None:
        nested = self._compute(_load("cereal_desem.json"))
        # Stille-link-drop-tripwire: de roggebloem (100 g) van de grandchild MOET in de totale
        # bloem zitten - resolvet de Voordeeg->desem-link niet, dan was dit 1200 (niet 1300).
        self.assertEqual(nested["total_flour"], 1300.0)  # 1000 hoofd + 200 voordeeg + 100 desem
        self.assertEqual(nested["prefermented_pct"], 23.1)  # (200 + 100) / 1300

    def test_verschuiving_tov_platte_plaatsing(self) -> None:
        # De bug die we fixen: de desem plat als leaven-ingredient aan het hoofddeeg
        # (is_flour=False -> 0 bloem). De geneste plaatsing rolt de roggebloem WEL op.
        flat = _load("cereal_desem.json")  # vers geladen, muteren mag
        voordeeg = next(c for c in flat["components"] if c["name"] == "Voordeeg")
        voordeeg["components"] = []  # geen grandchild meer
        flat["recipes"][0]["ingredients"].append(
            {
                "ingredient_name": "Rogge desem",
                "percentage": None,
                "amount_grams": 200,
                "unit": "g",
                "is_flour": False,
                "role": "leaven",
                "source_text": "Rogge desem 200",
                "confidence": "hoog",
            }
        )
        nested = self._compute(_load("cereal_desem.json"))
        flat_calc = self._compute(flat)
        self.assertGreater(nested["prefermented_pct"], flat_calc["prefermented_pct"])  # 23.1 > 16.7
        self.assertGreater(nested["total_flour"], flat_calc["total_flour"])  # 1300 > 1200

    def test_naam_mismatch_dropt_grandchild_stil(self) -> None:
        # Misbruik-tripwire: de calc resolvet child_name EXACT (geen normalize_name); een
        # spelvariant resolvet niet en de grandchild verdwijnt stil uit de bloem-roll-up.
        raw = _load("cereal_desem.json")
        voordeeg = next(c for c in raw["components"] if c["name"] == "Voordeeg")
        voordeeg["components"][0]["child_name"] = "Roggedesem"  # geen exacte match
        broken = self._compute(raw)
        self.assertEqual(broken["total_flour"], 1200.0)  # de roggebloem viel weg (de stille drop)


class _ConfirmFixtureCase(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.superuser = User.objects.create_superuser("golden_super", "g@x.nl", "pw123456")

    def _import(self, fixture: dict[str, Any]) -> RecipeImport:
        return RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=fixture,
        )


class DoubleNestingTests(_ConfirmFixtureCase):
    """dubbele_nesting: voordeeg-in-voordeeg (depth-2) + een inclusie-rol in het hoofddeeg."""

    @mock.patch(LOG)
    def test_depth2_nesting_en_rolmix(self, _log: mock.Mock) -> None:
        confirm_import(self._import(_load("dubbele_nesting.json")), actor=self.superuser)

        scoped = Recipe.objects.for_tenant(self.tenant)
        walnoten = scoped.get(name="Walnotenbrood")
        levain = scoped.get(name="Levain")
        self.assertTrue(walnoten.components.filter(child_recipe__name="Levain").exists())
        self.assertTrue(levain.components.filter(child_recipe__name="Moederdesem").exists())
        # Rol-mix: de walnoten (inclusie) zijn geen bloem en breken de bloem-basis niet.
        walnoot_ing = walnoten.recipe_ingredients.get(ingredient__name="Walnoten")
        self.assertFalse(walnoot_ing.is_flour)


class CiabattaRollupTests(_ConfirmFixtureCase):
    """ciabatta: de poolish-bloem (300 g) rolt op in de totale bloem (~30% voorgefermenteerd)."""

    @mock.patch(LOG)
    def test_child_meel_rolt_op_in_totaal(self, _log: mock.Mock) -> None:
        confirm_import(self._import(_load("ciabatta.json")), actor=self.superuser)
        ciabatta = Recipe.objects.for_tenant(self.tenant).get(name="Ciabatta")
        ciabatta.final_weight = Decimal("1810")
        ciabatta.save(update_fields=["final_weight"])

        result = per_stuk(ciabatta, quantity=1)

        # De moat: de child-bloem wordt meegerekend (niet 0, niet alleen het hoofddeeg).
        self.assertIsNotNone(result.percent_prefermented_flour)
        assert result.percent_prefermented_flour is not None  # mypy
        # 300 / (700 + 300) = 30%; tolerantie voor de gist-yield-schaling (Tripwire 999,85).
        self.assertAlmostEqual(float(result.percent_prefermented_flour), 30, delta=2)
