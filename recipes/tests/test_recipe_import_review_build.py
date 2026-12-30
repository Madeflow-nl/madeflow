"""Tests voor de lees/render-kant van de review-API (`build_review`).

Dekt: hydratatie-weergave (werkend vs totaal, weekwater), child-verrijking +
opbouw-boom (guides/cyclus/queries), zekerheid-eerst-sortering, matchen tegen
bestaande tenant-recepten, en de gram/%-edit-koppeling. De edit/mutatie-API
(move_under/group/delete) staat in `test_recipe_import_review.py`.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.models_import import RecipeImport
from recipes.services.calc.bereken import Batch, bereken
from recipes.services.recipe_import.confirm import confirm_import
from recipes.services.recipe_import.review import build_review
from recipes.tests.recipe_import_factories import (
    _deduped_child,
    _flour,
    _ingredient,
    _liquid,
    _recipe_node,
)

_CONFIRM_LOG = "recipes.services.recipe_import.confirm.log_activity"


class HydrationViewTests(TwoTenantTestCase):
    """COMMIT_8c: display-rekensom werkend vs totaal; weekwater telt niet mee voor het deeg."""

    def _imp(self, ingredients: list[dict[str, Any]]) -> RecipeImport:
        raw = {
            "recipes": [_recipe_node("Meergranen", ingredients)],
            "components": [],
            "children": [],
            "flags": [],
        }
        return RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=raw,
        )

    def test_totaal_en_werkend_met_weekwater(self) -> None:
        imp = self._imp(
            [_flour("Bloem", 1000), _liquid("Water", 650), _liquid("Weekwater", 100, is_soak=True)]
        )
        hyd = build_review(imp)["recipes"][0]["hydration"]
        self.assertEqual(hyd["total"], 75)  # (650 + 100) / 1000
        self.assertEqual(hyd["working"], 65)  # 650 / 1000 (weekwater eruit)
        self.assertTrue(hyd["has_soak"])

    def test_zonder_weekwater_werkend_is_totaal(self) -> None:
        hyd = build_review(self._imp([_flour("Bloem", 1000), _liquid("Water", 700)]))["recipes"][0][
            "hydration"
        ]
        self.assertEqual(hyd["total"], 70)
        self.assertEqual(hyd["working"], 70)
        self.assertFalse(hyd["has_soak"])

    def test_geen_water_geen_hydratatie(self) -> None:
        hyd = build_review(self._imp([_flour("Bloem", 1000)]))["recipes"][0]["hydration"]
        self.assertIsNone(hyd)


class BuildReviewChildrenTests(TwoTenantTestCase):
    """COMMIT_4: gedefinieerde childs krijgen hun component-ingredienten + calc mee (uitklap);
    ongedefinieerde childs blijven kaal (geen opbouw - T6)."""

    def _imp(self, raw: dict[str, Any]) -> RecipeImport:
        return RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=raw,
        )

    def _raw(self) -> dict[str, Any]:
        levain = _recipe_node("Levain", [_flour("Roggemeel", 150), _liquid("Water", 150)])
        return {
            "recipes": [],
            "components": [levain],
            "children": [
                _deduped_child("Levain", defined=True),
                _deduped_child("Poolish", defined=False),
            ],
            "flags": [],
        }

    def test_gedefinieerde_child_krijgt_ingredienten_en_calc(self) -> None:
        review = build_review(self._imp(self._raw()))
        by_name = {c["canonical_name"]: c for c in review["children"]}

        levain = by_name["Levain"]
        self.assertEqual(
            [i["ingredient_name"] for i in levain["ingredients"]], ["Roggemeel", "Water"]
        )
        self.assertEqual(levain["calc"]["lines"][0]["grams"], 150.0)
        self.assertEqual(levain["calc"]["lines"][1]["pct"], 100.0)  # 150 water / 150 bloem

    def test_ongedefinieerde_child_blijft_kaal(self) -> None:
        review = build_review(self._imp(self._raw()))
        poolish = next(c for c in review["children"] if c["canonical_name"] == "Poolish")
        # Niets uit te klappen: geen opbouw -> geen ingredienten/calc (T6).
        self.assertNotIn("ingredients", poolish)
        self.assertNotIn("calc", poolish)

    def test_child_verrijking_doet_geen_extra_queries(self) -> None:
        # Child-verrijking (compute per defined child) is puur: 0 extra queries. Basis 3
        # (bestaande recept-namen + ingredient-suggesties + conventie-profiel; geen
        # hoofdrecept -> geen golden-query) + 2 voor de structuur-match (FASE 2: ingredienten
        # + composities, één keer gebatcht; de actieve-recepten-lijst wordt hergebruikt van de
        # basis-query, geen tweede fetch) + 1 voor de ingredienten-van-bestaande-recepten
        # (inhoud-toets bij een naam-match) + 1 voor de conflict-grendel-namen incl.
        # gearchiveerd (voordeur = achterdeur).
        imp = self._imp(self._raw())
        with self.assertNumQueries(7):
            build_review(imp)

    def _nested(self, deep: bool = False) -> dict[str, Any]:
        """Cereal -> [Voordeeg -> Rogge desem, Soaker]. `deep` voegt een 4e laag + cyclus toe."""
        voordeeg = _recipe_node("Voordeeg", [_flour("Tarwebloem", 200), _liquid("Water", 200)])
        voordeeg["components"] = [{"child_name": "Rogge desem", "role": "voorbereiding"}]
        desem = _recipe_node("Rogge desem", [_flour("Roggemeel", 100), _liquid("Water", 100)])
        soaker = _recipe_node("Soaker", [_flour("Zaden", 50)])
        cereal = _recipe_node("Cereal", [_flour("Tarwebloem", 1000), _liquid("Water", 600)])
        cereal["components"] = [
            {"child_name": "Voordeeg", "role": "voorbereiding"},
            {"child_name": "Soaker", "role": "voorbereiding"},
        ]
        components = [voordeeg, desem, soaker]
        children = [
            _deduped_child("Voordeeg", defined=True),
            _deduped_child("Rogge desem", defined=True),
            _deduped_child("Soaker", defined=True),
        ]
        if deep:
            # 4e laag + cyclus: de desem wijst naar een Starter die terug naar de Voordeeg
            # wijst (cyclus). De visited-guard mag niet ontsporen.
            desem["components"] = [{"child_name": "Starter", "role": "voorbereiding"}]
            starter = _recipe_node("Starter", [_flour("Roggemeel", 50)])
            starter["components"] = [{"child_name": "Voordeeg", "role": "voorbereiding"}]
            components.append(starter)
            children.append(_deduped_child("Starter", defined=True))
        return {"recipes": [cereal], "components": components, "children": children, "flags": []}

    def test_opbouwboom_per_recept_met_guides(self) -> None:
        review = build_review(self._imp(self._nested()))
        tree = review["recipes"][0]["tree"]
        rows = {n["canonical_name"]: n for n in tree}
        # Tree-volgorde (DFS): Voordeeg, z'n grandchild Rogge desem, dan Soaker.
        self.assertEqual([n["canonical_name"] for n in tree], ["Voordeeg", "Rogge desem", "Soaker"])
        # Voordeeg: directe child, niet de laatste -> tee, geen voorouder-kanaal.
        self.assertEqual(rows["Voordeeg"]["depth"], 0)
        self.assertEqual(rows["Voordeeg"]["connector"], "tee")
        self.assertEqual(rows["Voordeeg"]["guides"], [])
        # Rogge desem: grandchild; het Cereal-kanaal loopt door (Soaker komt nog) -> guides=[True];
        # zelf laatste kind van Voordeeg -> elbow. Geen stille drop: hij zit in de boom.
        self.assertEqual(rows["Rogge desem"]["depth"], 1)
        self.assertEqual(rows["Rogge desem"]["guides"], [True])
        self.assertEqual(rows["Rogge desem"]["connector"], "elbow")
        # Soaker: laatste directe child -> elbow.
        self.assertEqual(rows["Soaker"]["connector"], "elbow")
        # Verrijking blijft: de gedefinieerde Voordeeg draagt z'n ingredienten + calc.
        self.assertEqual(
            [i["ingredient_name"] for i in rows["Voordeeg"]["ingredients"]], ["Tarwebloem", "Water"]
        )
        self.assertIn("calc", rows["Voordeeg"])
        # Niets verdwijnt naar de losse-lijst: alle childs zitten in de boom.
        self.assertEqual(review["children"], [])

    def test_diepe_nesting_en_cyclus_zonder_query_per_laag(self) -> None:
        # Misbruik-scenario: 4+ lagen + een cyclus mogen niet ontsporen of N+1 trekken. De
        # query-telling moet GELIJK zijn aan de ondiepe boom (geen query per laag).
        shallow_imp = self._imp(self._nested())
        deep_imp = self._imp(self._nested(deep=True))
        # 4 = 3 basis + 1 golden; + 2 structuur-match (FASE 2, gebatcht; actieve-recepten-lijst
        # hergebruikt van de basis-query) + 1 inhoud-toets + 1 conflict-grendel-namen incl.
        # gearchiveerd = 8.
        with self.assertNumQueries(8):
            shallow = build_review(shallow_imp)
        with self.assertNumQueries(8):  # GELIJK aan de ondiepe boom: geen query per laag
            deep = build_review(deep_imp)
        # Cyclus-guard: elke knoop één keer (Starter wijst terug naar Voordeeg -> stop, geen
        # oneindige boom).
        self.assertEqual(
            [n["canonical_name"] for n in deep["recipes"][0]["tree"]],
            ["Voordeeg", "Rogge desem", "Starter", "Soaker"],
        )
        self.assertEqual(len(shallow["recipes"][0]["tree"]), 3)


class BuildReviewSortingTests(TwoTenantTestCase):
    """COMMIT_8a: zekerheid-eerst - te controleren recepten bovenaan, met `flagged` + bron."""

    def _imp(self, raw: dict[str, Any]) -> RecipeImport:
        return RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=raw,
        )

    def test_onzeker_bovenaan_met_flagged_en_source_text(self) -> None:
        raw = {
            # Schoon staat eerst in de bron, maar moet ONDER het geflagde recept landen.
            "recipes": [
                _recipe_node("Schoon", [_ingredient("Bloem", 100, is_flour=True)]),
                _recipe_node("Scheef", [_ingredient("Bloem", 90, is_flour=True)]),
            ],
            "components": [],
            "children": [],
            "flags": [{"kind": "flour_sum", "message": "bloem 90%", "subject": "Scheef"}],
        }
        review = build_review(self._imp(raw))

        self.assertEqual([r["name"] for r in review["recipes"]], ["Scheef", "Schoon"])
        self.assertTrue(review["recipes"][0]["flagged"])
        self.assertFalse(review["recipes"][1]["flagged"])
        # De bron blijft per ingredient beschikbaar voor de verificatie-weergave.
        self.assertTrue(review["recipes"][0]["ingredients"][0]["source_text"])

    def test_naam_conflict_telt_als_flagged(self) -> None:
        Recipe.objects.create(tenant=self.tenant, name="Bestaand")
        raw = {
            "recipes": [_recipe_node("Bestaand", [_ingredient("Bloem", 100, is_flour=True)])],
            "components": [],
            "children": [],
            "flags": [],
        }
        review = build_review(self._imp(raw))
        self.assertTrue(review["recipes"][0]["flagged"])
        self.assertTrue(review["recipes"][0]["name_conflict"])


class ArchivedNameConflictTests(TwoTenantTestCase):
    """Voordeur = achterdeur: de naam-conflict-grendel toetst op ALLE tenant-recepten (óók
    gearchiveerde), want de DB unique_together (tenant, name) telt die mee en confirm zou een
    import met een bezette naam blokkeren. Regressie: eerder liet review een gearchiveerde-naam-
    botsing door als 'schoon', waarna confirm 'm stil weigerde ('naam bestaat al')."""

    def _imp(self, raw: dict[str, Any]) -> RecipeImport:
        return RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=raw,
        )

    def test_hoofdrecept_botst_met_gearchiveerd_recept(self) -> None:
        Recipe.objects.create(tenant=self.tenant, name="Pain aux cereales", is_active=False)
        raw = {
            "recipes": [_recipe_node("Pain aux cereales", [_flour("Bloem", 1000)])],
            "components": [],
            "children": [],
            "flags": [],
        }
        recipe = build_review(self._imp(raw))["recipes"][0]
        # De grendel ziet de botsing nu (was False vóór de fix) -> geflagd + op slot.
        self.assertTrue(recipe["name_conflict"])
        self.assertTrue(recipe["unresolved_conflict"])
        self.assertTrue(recipe["flagged"])
        # Maar NIET als koppelbaar voorstel: aan een gearchiveerd (dood) recept koppel je niet.
        self.assertIsNone(recipe["match_suggestion"])

    def test_actief_recept_blijft_koppelbaar(self) -> None:
        # Regressie-vangnet: een botsing met een ACTIEF recept houdt zijn match_suggestion
        # (koppelen blijft mogelijk), de grendel gedraagt zich niet als de archived-tak.
        active = Recipe.objects.create(tenant=self.tenant, name="Pain aux cereales")
        raw = {
            "recipes": [_recipe_node("Pain aux cereales", [_flour("Bloem", 1000)])],
            "components": [],
            "children": [],
            "flags": [],
        }
        recipe = build_review(self._imp(raw))["recipes"][0]
        self.assertTrue(recipe["name_conflict"])
        self.assertEqual(recipe["match_suggestion"]["recipe_id"], active.pk)

    def test_component_botst_met_gearchiveerd_recept_krijgt_archived_flag(self) -> None:
        Recipe.objects.create(tenant=self.tenant, name="Levain", is_active=False)
        brood = _recipe_node("Desembrood", [_flour("Bloem", 1000)])
        brood["components"] = [{"child_name": "Levain", "role": "voorbereiding"}]
        raw = {
            "recipes": [brood],
            "components": [_recipe_node("Levain", [_flour("Roggemeel", 150)])],
            "children": [_deduped_child("Levain", defined=True)],
            "flags": [],
        }
        review = build_review(self._imp(raw))
        # De boom-node van het bereikte component krijgt het archived-signaal (UI biedt hernoemen
        # i.p.v. een lege koppel-picker) en geen koppel-voorstel (dood recept).
        levain = next(n for n in review["recipes"][0]["tree"] if n["canonical_name"] == "Levain")
        self.assertTrue(levain.get("archived_name_conflict"))
        self.assertNotIn("match_suggestion", levain)
        # En het bereikende hoofdrecept staat op slot (fail-closed, net als confirm).
        self.assertTrue(review["recipes"][0]["unresolved_conflict"])


class MatchExistingTests(TwoTenantTestCase):
    """COMMIT_5: matchen tegen bestaande tenant-recepten (childs EN hoofdrecepten) -
    match-voorstel + kandidaat-picker + de koppel-keuze, tenant-gescopt, nooit auto."""

    def setUp(self) -> None:
        super().setUp()
        self.superuser = User.objects.create_superuser("mtch_super", "mt@x.nl", "pw123456")
        self.su = Client()
        self.su.force_login(self.superuser)

    def _imp(self, raw: dict[str, Any]) -> RecipeImport:
        return RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=raw,
        )

    def _edit(self, imp: RecipeImport, payload: dict[str, Any]) -> Any:
        url = reverse("recipes:recipe_import_edit", args=[imp.pk])
        return self.su.patch(url, data=json.dumps(payload), content_type="application/json")

    def _recipe_with_ings(self, name: str, ingredient_names: list[str]) -> Recipe:
        """Een bestaand DB-recept met ingredienten, voor de inhoud-toets bij een naam-match."""
        recipe = Recipe.objects.create(tenant=self.tenant, name=name)
        for order, ing_name in enumerate(ingredient_names):
            ingredient, _ = Ingredient.objects.get_or_create(tenant=self.tenant, name=ing_name)
            RecipeIngredient.objects.create(
                recipe=recipe,
                ingredient=ingredient,
                percentage=Decimal("100"),
                input_mode="pct",
                is_flour=(order == 0),
                display_order=order,
            )
        return recipe

    def test_match_suggestion_child_en_hoofdrecept(self) -> None:
        ex_brood = Recipe.objects.create(tenant=self.tenant, name="Desembrood")
        # Bestaande Levain met DEZELFDE ingredienten als de import -> inhoud klopt, match toont.
        ex_levain = self._recipe_with_ings("Levain", ["Roggemeel", "Water"])
        raw = {
            "recipes": [_recipe_node("Desembrood", [_flour("Bloem", 1000)])],
            "components": [
                _recipe_node("Levain", [_flour("Roggemeel", 150), _liquid("Water", 150)])
            ],
            "children": [_deduped_child("Levain", defined=True)],
            "flags": [],
        }
        review = build_review(self._imp(raw))

        # Hoofdrecept-match blijft naam-gebaseerd (naam-uniciteit is een echte botsing).
        self.assertEqual(
            review["recipes"][0]["match_suggestion"],
            {"recipe_id": ex_brood.pk, "name": "Desembrood"},
        )
        # Component-match is inhoud-getoetst + verrijkt: id/naam + de bestaande ingredienten en
        # wat overeenkomt (zodat de bakker ziet WAAR het op lijkt).
        levain = next(c for c in review["children"] if c["canonical_name"] == "Levain")
        self.assertEqual(levain["match_suggestion"]["recipe_id"], ex_levain.pk)
        self.assertEqual(levain["match_suggestion"]["ingredients"], ["Roggemeel", "Water"])
        self.assertEqual(sorted(levain["match_suggestion"]["shared"]), ["Roggemeel", "Water"])

    def test_geen_match_bij_zelfde_naam_andere_inhoud(self) -> None:
        # De gemelde bug: een bestaande "Soaker" met TOTAAL andere inhoud mag geen koppel-
        # suggestie geven (fail-closed), anders koppel je je import aan een vreemd recept en
        # gooit confirm je eigen soaker weg.
        self._recipe_with_ings("Soaker", ["Lijnzaad", "Zonnebloempit"])
        raw = {
            "recipes": [],
            "components": [_recipe_node("Soaker", [_flour("Sesam", 50), _liquid("Water", 50)])],
            "children": [_deduped_child("Soaker", defined=True)],
            "flags": [],
        }
        review = build_review(self._imp(raw))
        soaker = next(c for c in review["children"] if c["canonical_name"] == "Soaker")
        self.assertNotIn("match_suggestion", soaker)

    def test_ongedefinieerde_child_matcht_nog_op_naam(self) -> None:
        # Een ongedefinieerde child (geen eigen ingredienten) heeft niets te vergelijken en
        # niets te verliezen bij koppelen -> de kale naam-match blijft, zodat je 'm aan je
        # bestaande recept kunt hangen.
        existing = self._recipe_with_ings("Poolish", ["Tarwebloem", "Water"])
        raw = {
            "recipes": [],
            "components": [],
            "children": [_deduped_child("Poolish", defined=False)],
            "flags": [],
        }
        review = build_review(self._imp(raw))
        poolish = next(c for c in review["children"] if c["canonical_name"] == "Poolish")
        self.assertEqual(poolish["match_suggestion"]["recipe_id"], existing.pk)

    def test_geen_match_geen_voorstel(self) -> None:
        raw = {
            "recipes": [_recipe_node("Nieuwbrood", [_flour("Bloem", 1000)])],
            "components": [],
            "children": [],
            "flags": [],
        }
        review = build_review(self._imp(raw))
        self.assertIsNone(review["recipes"][0]["match_suggestion"])

    def test_candidates_zijn_tenant_gescopt(self) -> None:
        Recipe.objects.create(tenant=self.tenant, name="Mijn Desem")
        Recipe.objects.create(tenant=self.other_tenant, name="Andermans Desem")
        review = build_review(
            self._imp({"recipes": [], "components": [], "children": [], "flags": []})
        )
        names = [c["name"] for c in review["candidates"]]
        self.assertIn("Mijn Desem", names)
        self.assertNotIn("Andermans Desem", names)

    def test_gearchiveerd_recept_telt_als_conflict_maar_niet_als_koppel_voorstel(self) -> None:
        # Een gearchiveerd recept (is_active=False) mag NIET als koppel-voorstel (match_suggestion)
        # of in de koppel-picker (candidates) opduiken - koppelen aan een dood recept wil je niet.
        # Maar het telt WEL als naam-conflict: de DB unique_together (tenant, name) houdt de naam
        # bezet, dus confirm zou de import anders stil blokkeren (voordeur = achterdeur).
        Recipe.objects.create(tenant=self.tenant, name="Oud Desem", is_active=False)
        raw = {
            "recipes": [_recipe_node("Oud Desem", [_flour("Bloem", 1000)])],
            "components": [],
            "children": [],
            "flags": [],
        }
        review = build_review(self._imp(raw))

        self.assertIsNone(review["recipes"][0]["match_suggestion"])
        self.assertNotIn("Oud Desem", [c["name"] for c in review["candidates"]])
        # Wél geflagd + op slot (was vóór de fix ten onrechte 'schoon').
        self.assertTrue(review["recipes"][0]["name_conflict"])
        self.assertTrue(review["recipes"][0]["unresolved_conflict"])

    def test_gearchiveerd_subrecept_geeft_geen_child_match(self) -> None:
        # Zelfde gat op component-niveau: een gearchiveerde "Soaker" mag geen match-voorstel
        # voor de geïmporteerde Soaker geven (de bug die een vreemde soaker koppelde).
        Recipe.objects.create(tenant=self.tenant, name="Soaker", is_active=False)
        raw = {
            "recipes": [],
            "components": [_recipe_node("Soaker", [_flour("Zaden", 50)])],
            "children": [_deduped_child("Soaker", defined=True)],
            "flags": [],
        }
        review = build_review(self._imp(raw))
        soaker = next(c for c in review["children"] if c["canonical_name"] == "Soaker")
        self.assertNotIn("match_suggestion", soaker)

    def test_link_existing_slaat_koppeling_op(self) -> None:
        existing = Recipe.objects.create(tenant=self.tenant, name="Levain")
        imp = self._imp(
            {
                "recipes": [],
                "components": [],
                "children": [_deduped_child("Levain", defined=False)],
                "flags": [],
            }
        )
        resp = self._edit(
            imp,
            {"action": "link_existing", "child_name": "Levain", "existing_recipe_id": existing.pk},
        )
        self.assertEqual(resp.status_code, 200)
        imp.refresh_from_db()
        self.assertEqual(imp.raw_parse["links"]["levain"], existing.pk)
        # De review-payload toont de gekozen koppeling terug.
        review = build_review(imp)
        levain = next(c for c in review["children"] if c["canonical_name"] == "Levain")
        self.assertEqual(levain["linked_recipe_id"], existing.pk)

    def test_link_existing_cross_tenant_geweigerd(self) -> None:
        other = Recipe.objects.create(tenant=self.other_tenant, name="Levain")
        imp = self._imp({"recipes": [], "components": [], "children": [], "flags": []})
        resp = self._edit(
            imp, {"action": "link_existing", "child_name": "Levain", "existing_recipe_id": other.pk}
        )
        self.assertEqual(resp.status_code, 400)
        imp.refresh_from_db()
        self.assertNotIn("links", imp.raw_parse)


class BuildReviewConflictStatusTests(TwoTenantTestCase):
    """Conflict-grendel-COMMIT_2: `build_review` levert per recept de single-source-waarheid
    `unresolved_conflict` (eigen naamconflict OF een bereikbare component met onopgelost
    conflict) + her-vlagt zo'n recept zodat het in "Te controleren" landt. Spiegelt de
    post-hoc blokkade van confirm, vooraf, met herstelpad."""

    def _imp(self, raw: dict[str, Any]) -> RecipeImport:
        return RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=raw,
        )

    def _cereal_met_soaker(self) -> dict[str, Any]:
        """Schoon hoofdrecept Cereal dat een Soaker-component bereikt (de bug-vorm)."""
        soaker = _recipe_node("Soaker", [_flour("Zaden", 50)])
        cereal = _recipe_node("Cereal", [_flour("Bloem", 1000), _liquid("Water", 600)])
        cereal["components"] = [{"child_name": "Soaker", "role": "voorbereiding"}]
        return {
            "recipes": [cereal],
            "components": [soaker],
            "children": [_deduped_child("Soaker", defined=True)],
            "flags": [],
        }

    def test_eigen_naamconflict_onopgelost_is_unresolved(self) -> None:
        Recipe.objects.create(tenant=self.tenant, name="Bestaand")
        raw = {
            "recipes": [_recipe_node("Bestaand", [_flour("Bloem", 1000)])],
            "components": [],
            "children": [],
            "flags": [],
        }
        recipe = build_review(self._imp(raw))["recipes"][0]
        self.assertTrue(recipe["unresolved_conflict"])
        self.assertEqual(recipe["conflict_names"], ["Bestaand"])
        self.assertTrue(recipe["flagged"])

    def test_schoon_recept_dat_bestaande_component_bereikt_wordt_hervlagd(self) -> None:
        # Regressie voor de gemelde bug: Cereal heeft zelf GEEN naamconflict, maar trekt via
        # _reachable_components de Soaker mee - en die bestaat al. Vroeger: post-hoc blokkade
        # na bevestigen. Nu: vooraf zichtbaar + her-gevlagd.
        Recipe.objects.create(tenant=self.tenant, name="Soaker")
        recipe = build_review(self._imp(self._cereal_met_soaker()))["recipes"][0]
        self.assertFalse(recipe["name_conflict"])  # eigen naam botst niet
        self.assertTrue(recipe["unresolved_conflict"])  # maar de bereikbare component wel
        self.assertEqual(recipe["conflict_names"], ["Soaker"])
        self.assertTrue(recipe["flagged"])  # landt in "Te controleren"

    def test_component_conflict_met_rename_telt_als_opgelost(self) -> None:
        Recipe.objects.create(tenant=self.tenant, name="Soaker")
        raw = self._cereal_met_soaker()
        raw["components"][0]["conflict_resolution"] = "rename:Soaker (import)"
        recipe = build_review(self._imp(raw))["recipes"][0]
        self.assertFalse(recipe["unresolved_conflict"])
        self.assertEqual(recipe["conflict_names"], [])

    def test_component_conflict_met_link_telt_als_opgelost(self) -> None:
        existing = Recipe.objects.create(tenant=self.tenant, name="Soaker")
        raw = self._cereal_met_soaker()
        raw["links"] = {"soaker": existing.pk}
        recipe = build_review(self._imp(raw))["recipes"][0]
        self.assertFalse(recipe["unresolved_conflict"])
        self.assertEqual(recipe["conflict_names"], [])

    def test_weggeklikte_match_zonder_resolutie_blijft_onopgelost(self) -> None:
        # Een weggeklikte match (oud "Nieuw aanmaken") muteert raw_parse niet: geen
        # conflict_resolution, geen link -> de component botst nog steeds.
        Recipe.objects.create(tenant=self.tenant, name="Soaker")
        recipe = build_review(self._imp(self._cereal_met_soaker()))["recipes"][0]
        self.assertTrue(recipe["unresolved_conflict"])

    def test_geen_conflict_is_schoon(self) -> None:
        recipe = build_review(self._imp(self._cereal_met_soaker()))["recipes"][0]
        self.assertFalse(recipe["unresolved_conflict"])
        self.assertEqual(recipe["conflict_names"], [])
        self.assertFalse(recipe["flagged"])

    def test_collision_is_tenant_gescopt(self) -> None:
        # Een gelijknamige component in de ANDERE tenant telt niet als conflict.
        Recipe.objects.create(tenant=self.other_tenant, name="Soaker")
        recipe = build_review(self._imp(self._cereal_met_soaker()))["recipes"][0]
        self.assertFalse(recipe["unresolved_conflict"])

    def test_tree_node_draagt_component_conflict_resolution(self) -> None:
        # COMMIT_3: de boom-node spiegelt de gekozen resolutie van zijn component, zodat de UI
        # de done-staat server-led toont (geen JS-kopie van raw_parse).
        Recipe.objects.create(tenant=self.tenant, name="Soaker")
        raw = self._cereal_met_soaker()
        raw["components"][0]["conflict_resolution"] = "rename:Soaker (import)"
        tree = build_review(self._imp(raw))["recipes"][0]["tree"]
        soaker_node = next(n for n in tree if n["canonical_name"] == "Soaker")
        self.assertEqual(soaker_node["conflict_resolution"], "rename:Soaker (import)")

    def test_tree_node_zonder_resolutie_heeft_geen_veld(self) -> None:
        Recipe.objects.create(tenant=self.tenant, name="Soaker")
        tree = build_review(self._imp(self._cereal_met_soaker()))["recipes"][0]["tree"]
        soaker_node = next(n for n in tree if n["canonical_name"] == "Soaker")
        self.assertNotIn("conflict_resolution", soaker_node)

    def test_conflict_status_doet_geen_extra_query(self) -> None:
        # De bereikbaarheids-check (_reachable_components) is puur: de query-telling blijft
        # gelijk aan een boom zonder conflict-veld (4 = 3 basis + 1 golden) + 2 structuur-match
        # (actieve-recepten-lijst hergebruikt van de basis-query) + 1 voor de ingredienten-van-
        # bestaande-recepten (inhoud-toets, gebatcht; alleen als er een bestaand recept is, zoals
        # hier de Soaker) + 1 conflict-grendel-namen incl. gearchiveerd.
        Recipe.objects.create(tenant=self.tenant, name="Soaker")
        imp = self._imp(self._cereal_met_soaker())
        with self.assertNumQueries(8):
            build_review(imp)


class GramAndPercentEditTests(TwoTenantTestCase):
    """COMMIT_2 (review-v2): % EN grammen corrigeerbaar; een %-edit op een gram-recept
    wordt intern een gram-edit zodat de correctie bij bevestigen telt (geen stille drop)."""

    def setUp(self) -> None:
        super().setUp()
        self.superuser = User.objects.create_superuser("ge_super", "ge@x.nl", "pw123456")
        self.su = Client()
        self.su.force_login(self.superuser)

    def _gram_imp(self) -> RecipeImport:
        # Gram-recept: 1000 g bloem + 600 g water (= 60% hydratatie).
        raw = {
            "recipes": [_recipe_node("Grambrood", [_flour("Bloem", 1000), _liquid("Water", 600)])],
            "components": [],
            "children": [],
            "flags": [],
        }
        return RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=raw,
        )

    def _edit(self, imp: RecipeImport, payload: dict[str, Any]) -> Any:
        url = reverse("recipes:recipe_import_edit", args=[imp.pk])
        return self.su.patch(url, data=json.dumps(payload), content_type="application/json")

    def test_gram_edit_slaat_grammen_op_en_calc_herrekent_pct(self) -> None:
        imp = self._gram_imp()
        resp = self._edit(
            imp,
            {
                "action": "edit_ingredient",
                "recipe_index": 0,
                "ingredient_index": 1,
                "amount_grams": 700,
            },
        )
        self.assertEqual(resp.status_code, 200)
        imp.refresh_from_db()
        self.assertEqual(imp.raw_parse["recipes"][0]["ingredients"][1]["amount_grams"], 700)
        # De getoonde % volgt uit de calc: 700 / 1000 = 70%.
        calc = build_review(imp)["recipes"][0]["calc"]
        self.assertEqual(calc["lines"][1]["pct"], 70.0)

    def test_pct_edit_op_gram_recept_wordt_gram_edit(self) -> None:
        imp = self._gram_imp()
        resp = self._edit(
            imp,
            {
                "action": "edit_ingredient",
                "recipe_index": 0,
                "ingredient_index": 1,
                "percentage": 70,
            },
        )
        self.assertEqual(resp.status_code, 200)
        imp.refresh_from_db()
        water = imp.raw_parse["recipes"][0]["ingredients"][1]
        # 70% van 1000 g bloem = 700 g, opgeslagen in grammen (zodat confirm het pakt).
        self.assertEqual(water["amount_grams"], 700.0)
        self.assertEqual(water["percentage"], 70)

    @mock.patch(_CONFIRM_LOG)
    def test_pct_edit_telt_bij_confirm_geen_stille_drop(self, _log: mock.Mock) -> None:
        # Noord-ster: een %-correctie op een gram-recept verandert na bevestigen het gewicht.
        imp = self._gram_imp()
        self._edit(
            imp,
            {
                "action": "edit_ingredient",
                "recipe_index": 0,
                "ingredient_index": 1,
                "percentage": 70,
            },
        )
        imp.refresh_from_db()

        confirm_import(imp, actor=self.superuser)

        recipe = Recipe.objects.for_tenant(self.tenant).get(name="Grambrood")
        # R11b: een procentregel bewaart alleen het %, de gram rekent de motor op de batch.
        water = next(
            i
            for c in bereken(recipe, Batch(recipe.batch_g)).components
            for i in c.ingredients
            if i.ingredient_name == "Water"
        )
        self.assertEqual(water.grams.quantize(Decimal("0.01")), Decimal("700.00"))  # niet 600

    def test_bloem_gram_edit_verschuift_andere_pct(self) -> None:
        # Een bloem-regel in grammen aanpassen verschuift de andere %'s via de engine.
        imp = self._gram_imp()
        self._edit(
            imp,
            {
                "action": "edit_ingredient",
                "recipe_index": 0,
                "ingredient_index": 0,
                "amount_grams": 2000,
            },
        )
        imp.refresh_from_db()
        calc = build_review(imp)["recipes"][0]["calc"]
        # Bloem nu 2000 g -> water 600 g = 30% (was 60%).
        self.assertEqual(calc["lines"][1]["pct"], 30.0)

    def test_pct_only_pct_edit_blijft_pct(self) -> None:
        # Pct-only recept (geen grammen): een %-edit blijft een %-edit (geen gram-conversie).
        raw = {
            "recipes": [
                _recipe_node(
                    "Pctbrood",
                    [_ingredient("Bloem", 100, is_flour=True), _ingredient("Water", 65)],
                )
            ],
            "components": [],
            "children": [],
            "flags": [],
        }
        imp = RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=raw,
        )
        self._edit(
            imp,
            {
                "action": "edit_ingredient",
                "recipe_index": 0,
                "ingredient_index": 1,
                "percentage": 70,
            },
        )
        imp.refresh_from_db()
        water = imp.raw_parse["recipes"][0]["ingredients"][1]
        self.assertEqual(water["percentage"], 70)
        self.assertIsNone(water["amount_grams"])

    def test_edit_na_weekwater_markering_crasht_niet(self) -> None:
        # Regressie: na een mark_soak staat is_soak op de regel; een volgende edit mocht
        # niet klappen op de sanity-herberekening (ParsedIngredient kent is_soak niet).
        imp = self._gram_imp()
        soak = self._edit(
            imp, {"action": "mark_soak", "recipe_index": 0, "ingredient_index": 1, "is_soak": True}
        )
        self.assertEqual(soak.status_code, 200)
        resp = self._edit(
            imp,
            {
                "action": "edit_ingredient",
                "recipe_index": 0,
                "ingredient_index": 0,
                "amount_grams": 1100,
            },
        )
        self.assertEqual(resp.status_code, 200)


class IngredientSuggestionTests(TwoTenantTestCase):
    """Naam-suggesties (datalist-payload) + hoofdletter-ongevoelige dedup bij bevestigen:
    samen voorkomen ze een dubbel ingredient ("water"/"Water")."""

    def setUp(self) -> None:
        super().setUp()
        self.superuser = User.objects.create_superuser("is_super", "is@x.nl", "pw123456")

    def _imp(self, ingredients: list[dict[str, Any]]) -> RecipeImport:
        raw = {
            "recipes": [_recipe_node("Brood", ingredients)],
            "components": [],
            "children": [],
            "flags": [],
        }
        return RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=raw,
        )

    def test_build_review_geeft_bestaande_ingredient_namen(self) -> None:
        # Eigen, niet-geseede namen zodat de assertie los staat van de base-fixtures.
        Ingredient.objects.create(tenant=self.tenant, name="Suggestiewater")
        Ingredient.objects.create(tenant=self.tenant, name="Suggestiemeel")

        names = build_review(self._imp([_flour("Bloem", 1000)]))["ingredient_candidates"]

        self.assertIn("Suggestiewater", names)
        self.assertIn("Suggestiemeel", names)

    def test_ingredient_candidates_tenant_gescopt(self) -> None:
        # Een ingredient van de ANDERE tenant lekt niet in de suggestie-lijst.
        Ingredient.objects.create(tenant=self.other_tenant, name="Andermansmeel-uniek")

        names = build_review(self._imp([_flour("Bloem", 1000)]))["ingredient_candidates"]

        self.assertNotIn("Andermansmeel-uniek", names)

    @mock.patch(_CONFIRM_LOG)
    def test_confirm_hergebruikt_bestaand_ingredient_hoofdletter_ongevoelig(
        self, _log: mock.Mock
    ) -> None:
        bestaand = Ingredient.objects.create(tenant=self.tenant, name="zeepkruid")
        imp = self._imp([_flour("Bloem", 1000), _liquid("Zeepkruid", 700)])

        confirm_import(imp, actor=self.superuser)

        # "Zeepkruid" matcht "zeepkruid" -> geen tweede record, gekoppeld aan het bestaande.
        self.assertEqual(
            Ingredient.objects.filter(tenant=self.tenant, name__iexact="zeepkruid").count(), 1
        )
        recipe = Recipe.objects.for_tenant(self.tenant).get(name="Brood")
        line = recipe.recipe_ingredients.get(ingredient__name="zeepkruid")
        self.assertEqual(line.ingredient_id, bestaand.id)
