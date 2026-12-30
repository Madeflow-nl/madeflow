"""Tests voor de recept-detail-pagina (shell sinds Fase 2 COMMIT_16).

Toegang: login vereist, minimaal ROLE_BAKER, tenant-isolatie (recept van een
andere tenant = 404). Pariteit: voor drie representatieve recepten (genest,
gram-only, pct) zijn de grammen uit het calculate-endpoint (de bron waar de
UI mee rekent) exact de engine-output (``recipe_calc.calculate``
met ``default_quantity``), en levert het detail-payload de complete structuur
waar de client zijn secties uit bouwt. Sinds Fase 2 (COMMIT_16) rendert de
page-view geen data meer; de API's zijn de te bewaken deuren.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.tests.stuk_van_het_recept import per_stuk


class RecipeDetailPageAccessTests(TwoTenantTestCase):
    """Misbruikscenario's: anoniem, te lage rol, andere tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Toegang Brood",
            input_mode="gram",
        )

    def test_anoniem_redirect_naar_login(self) -> None:
        self.client.logout()

        response = self.client.get(f"/recipes/{self.recipe.id}/")

        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)  # type: ignore[attr-defined]

    def test_rol_onder_baker_geweigerd(self) -> None:
        self.staff.role = TenantStaff.ROLE_EMPLOYEE
        self.staff.save()
        self.client.force_login(self.user)

        response = self.client.get(f"/recipes/{self.recipe.id}/")

        self.assertEqual(response.status_code, 403)

    def test_recept_andere_tenant_404(self) -> None:
        other_recipe = Recipe.objects.create(
            tenant=self.other_tenant,
            name="Vreemd Brood",
            input_mode="gram",
        )

        response = self.client.get(f"/recipes/{other_recipe.id}/")

        self.assertEqual(response.status_code, 404)

    def test_gearchiveerd_recept_404(self) -> None:
        self.recipe.is_active = False
        self.recipe.save()

        response = self.client.get(f"/recipes/{self.recipe.id}/")

        self.assertEqual(response.status_code, 404)

    def test_detail_rendert(self) -> None:
        response = self.client.get(f"/recipes/{self.recipe.id}/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Toegang Brood")

    def test_nieuw_route_rendert_leeg_scherm(self) -> None:
        response = self.client.get("/recipes/nieuw/")

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["detail_config"]["recipe_id"])
        # Geen schakelaar meer voor het rekenblad (COMMIT_15).
        self.assertNotIn("rekenblad_aan", response.context["detail_config"])

    def test_per_batch_toont_batchgewicht_en_stuksgewicht_pas_bij_meer_stuks(self) -> None:
        """De productowner 8 dec 2026: "Stuksgewicht 17130,43 g, 19700 g deeg / 1 stuks" is raar bij een batch."""
        nieuw = self.client.get("/recipes/nieuw/")

        # Drie: per batch (verkoop), per batch (verbruik) en sinds de rekenweg ook per stuk (R16e,
        # het batchgewicht is daar invoer; merge rekenweg + klikronde 9 dec).
        self.assertContains(nieuw, 'aria-label="Batchgewicht in gram"', count=3)
        self.assertContains(nieuw, 'x-show="batchStuksTonen()"', count=2)

    def test_subrecept_kiezer_heeft_een_eigen_scrollvak(self) -> None:
        """De productowner 8 dec 2026: geen oneindige lijst; zoekveld en "Maak aan" blijven staan."""
        nieuw = self.client.get("/recipes/nieuw/")

        self.assertContains(nieuw, 'class="rd-picker__lijst"')

    def test_geen_zin_nog_geen_ingredienten(self) -> None:
        """De productowner 8 dec 2026: "Nog geen ingrediënten - voeg de eerste toe" weg; voegt niets toe."""
        nieuw = self.client.get("/recipes/nieuw/")

        self.assertNotContains(nieuw, "Nog geen ingrediënten")
        self.assertNotContains(nieuw, "leegRecept()")

    def test_page_doet_geen_payload_werk(self) -> None:
        """Fase 2: de page-GET is een kale shell; sections/recipe_data
        bestaan niet meer in de context (de UI laadt alles via de API)."""
        response = self.client.get(f"/recipes/{self.recipe.id}/")

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("sections", response.context)
        self.assertNotIn("recipe_data", response.context)


class OudeUrlRedirectTests(TwoTenantTestCase):
    """Fase 2: oude sheet/wizard-URLs zijn vangnet-redirects naar het detail-scherm.

    De redirect zelf lekt niets (statisch doel, geen data); auth en
    tenant-isolatie worden op het doel-scherm afgedwongen (tests hierboven).
    """

    def setUp(self) -> None:
        super().setUp()
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Redirect Brood",
            input_mode="gram",
        )

    def test_sheet_met_id_redirect_naar_detail(self) -> None:
        response = self.client.get(f"/recipes/sheet/{self.recipe.id}/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], f"/recipes/{self.recipe.id}/")

    def test_wizard_met_id_redirect_naar_detail(self) -> None:
        response = self.client.get(f"/recipes/wizard/{self.recipe.id}/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], f"/recipes/{self.recipe.id}/")

    def test_sheet_zonder_id_redirect_naar_nieuw(self) -> None:
        response = self.client.get("/recipes/sheet/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/recipes/nieuw/")

    def test_wizard_zonder_id_redirect_naar_nieuw(self) -> None:
        response = self.client.get("/recipes/wizard/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/recipes/nieuw/")

    def test_redirect_omzeilt_tenant_isolatie_niet(self) -> None:
        """Andermans recipe_id: redirect verwijst door, het doel geeft 404."""
        other_recipe = Recipe.objects.create(
            tenant=self.other_tenant,
            name="Vreemd Brood",
            input_mode="gram",
        )

        response = self.client.get(f"/recipes/sheet/{other_recipe.id}/", follow=True)

        self.assertEqual(response.status_code, 404)

    def test_redirect_anoniem_eindigt_op_login(self) -> None:
        """Zonder login: redirect verwijst door, het doel stuurt naar login."""
        self.client.logout()

        response = self.client.get(f"/recipes/sheet/{self.recipe.id}/", follow=True)

        self.assertEqual(response.request["PATH_INFO"], "/login/")


class UsedInCountTests(TwoTenantTestCase):
    """used_in_count per component in het detail-payload (slot-regel-basis).

    Eén flat query; telt alleen actieve parent-recepten van de eigen tenant.
    """

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem U", category="meel")
        self.child = self._recipe("U Voordeeg")
        self.parent = self._recipe("U Brood")
        RecipeComposition.objects.create(
            parent_recipe=self.parent,
            child_recipe=self.child,
            role=ComponentRole.VOORBEREIDING,
            amount_grams=Decimal("100"),
            display_order=0,
        )

    def _recipe(self, name: str, *, tenant: Tenant | None = None, active: bool = True) -> Recipe:
        return Recipe.objects.create(
            tenant=tenant or self.tenant,
            name=name,
            input_mode="gram",
            is_active=active,
        )

    def _component_payload(self) -> dict[str, Any]:
        response = self.client.get(f"/recipes/api/recipes/{self.parent.id}/")
        self.assertEqual(response.status_code, 200)
        component: dict[str, Any] = response.json()["components"][0]
        return component

    def test_uniek_child_telt_1(self) -> None:
        self.assertEqual(self._component_payload()["used_in_count"], 1)

    def test_gedeeld_child_telt_2(self) -> None:
        other_parent = self._recipe("U Brood 2")
        RecipeComposition.objects.create(
            parent_recipe=other_parent,
            child_recipe=self.child,
            role=ComponentRole.VOORBEREIDING,
            display_order=0,
        )

        self.assertEqual(self._component_payload()["used_in_count"], 2)

    def test_inactieve_parent_telt_niet_mee(self) -> None:
        inactive = self._recipe("U Archief", active=False)
        RecipeComposition.objects.create(
            parent_recipe=inactive,
            child_recipe=self.child,
            role=ComponentRole.VOORBEREIDING,
            display_order=0,
        )

        self.assertEqual(self._component_payload()["used_in_count"], 1)

    def test_parent_andere_tenant_telt_niet_mee(self) -> None:
        vreemd = self._recipe("U Vreemd", tenant=self.other_tenant)
        RecipeComposition.objects.create(
            parent_recipe=vreemd,
            child_recipe=self.child,
            role=ComponentRole.VOORBEREIDING,
            display_order=0,
        )

        self.assertEqual(self._component_payload()["used_in_count"], 1)


class RecipeDetailPageParityTests(MadeFlowTestCase):
    """Calculate-API-grammen == engine-output, voor genest, gram-only en pct."""

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem P", category="meel")
        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="Water P", category="vloeistof"
        )

    def _add_ing(
        self,
        recipe: Recipe,
        ingredient: Ingredient,
        *,
        grams: str | None = None,
        pct: str | None = None,
        is_flour: bool = False,
        order: int = 0,
    ) -> None:
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=ingredient,
            amount_grams=Decimal(grams) if grams else None,
            percentage=Decimal(pct) if pct else None,
            input_mode="pct" if pct else "gram",
            is_flour=is_flour,
            display_order=order,
        )

    def _engine_rows(self, recipe: Recipe) -> dict[tuple[int | None, int, int], Decimal]:
        """Engine-grammen per (parent, component, ingredient), zelfde bron als de sheet."""
        result = per_stuk(recipe, quantity=recipe.default_quantity or 1)
        grams: dict[tuple[int | None, int, int], Decimal] = {}
        for comp in result.components:
            for ing in comp.ingredients:
                grams[(comp.parent_recipe_id, comp.recipe_id, ing.ingredient_id)] = ing.grams
        return grams

    def _calc_rows(self, recipe: Recipe) -> dict[tuple[int | None, int, int], float]:
        """GET het calculate-endpoint (de gram-bron van de UI), zelfde sleutel als de engine."""
        qty = recipe.default_quantity or 1
        response = self.client.get(f"/recipes/api/calculate/{recipe.id}/?quantity={qty}")
        self.assertEqual(response.status_code, 200)
        grams: dict[tuple[int | None, int, int], float] = {}
        for comp in response.json()["components"]:
            for ing in comp["ingredients"]:
                grams[(comp["parent_recipe_id"], comp["recipe_id"], ing["ingredient_id"])] = ing[
                    "grams"
                ]
        return grams

    def test_pariteit_genest_recept(self) -> None:
        desem = Recipe.objects.create(tenant=self.tenant, name="P Desem", input_mode="gram")
        self._add_ing(desem, self.bloem, grams="25", is_flour=True)
        self._add_ing(desem, self.water, grams="25", order=1)

        voordeeg = Recipe.objects.create(tenant=self.tenant, name="P Voordeeg", input_mode="gram")
        self._add_ing(voordeeg, self.bloem, grams="100", is_flour=True)
        self._add_ing(voordeeg, self.water, grams="100", order=1)
        RecipeComposition.objects.create(
            parent_recipe=voordeeg,
            child_recipe=desem,
            role=ComponentRole.VOORBEREIDING,
            amount_grams=Decimal("50"),
            display_order=0,
        )

        root = Recipe.objects.create(
            tenant=self.tenant,
            name="P Brood",
            input_mode="gram",
            final_weight=Decimal("925"),
            default_quantity=2,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        self._add_ing(root, self.bloem, grams="1000", is_flour=True)
        self._add_ing(root, self.water, grams="650", order=1)
        RecipeComposition.objects.create(
            parent_recipe=root,
            child_recipe=voordeeg,
            role=ComponentRole.VOORBEREIDING,
            amount_grams=Decimal("200"),
            display_order=0,
        )

        engine = self._engine_rows(root)

        # Structuur: het detail-payload levert de complete boom waar de
        # client zijn secties uit bouwt (directe component + geneste tak).
        detail = self.client.get(f"/recipes/api/recipes/{root.id}/").json()
        self.assertEqual(detail["components"][0]["child_recipe_id"], voordeeg.id)
        nested = {n["recipe_id"]: n for n in detail["nested_compositions"]}
        self.assertIn(desem.id, nested)
        self.assertEqual(nested[desem.id]["parent_recipe_id"], voordeeg.id)

        # Grammen: het calculate-endpoint (de gram-bron van de UI) is exact
        # de engine-output, voor elke (parent, recept, ingredient)-sleutel.
        calc = self._calc_rows(root)
        self.assertEqual(set(calc), set(engine))
        for key, engine_grams in engine.items():
            self.assertEqual(calc[key], float(engine_grams), f"sleutel {key}")

    def test_pariteit_gram_only(self) -> None:
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="P Gram",
            input_mode="gram",
            final_weight=Decimal("550"),
            default_quantity=3,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        self._add_ing(recipe, self.bloem, grams="1000", is_flour=True)
        self._add_ing(recipe, self.water, grams="650", order=1)

        engine = self._engine_rows(recipe)
        calc = self._calc_rows(recipe)

        self.assertEqual(set(calc), set(engine))
        for key, engine_grams in engine.items():
            self.assertEqual(calc[key], float(engine_grams))

    def test_pariteit_pct(self) -> None:
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="P Pct",
            input_mode="pct",
            final_weight=Decimal("825"),
            default_quantity=2,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        self._add_ing(recipe, self.bloem, pct="100", is_flour=True)
        self._add_ing(recipe, self.water, pct="65", order=1)

        engine = self._engine_rows(recipe)
        calc = self._calc_rows(recipe)

        for key, engine_grams in engine.items():
            self.assertEqual(calc[key], float(engine_grams))
        # Bekende uitkomst: 2 stuks x 825g = 1650g deeg, meel-anker 1000g.
        self.assertEqual(calc[(None, recipe.id, self.bloem.id)], 1000.0)
        self.assertEqual(calc[(None, recipe.id, self.water.id)], 650.0)

    def test_zonder_final_weight_geen_500_definitie_waarden(self) -> None:
        recipe = Recipe.objects.create(tenant=self.tenant, name="P Zonder", input_mode="gram")
        self._add_ing(recipe, self.bloem, grams="300", is_flour=True)

        page = self.client.get(f"/recipes/{recipe.id}/")
        self.assertEqual(page.status_code, 200)

        detail = self.client.get(f"/recipes/api/recipes/{recipe.id}/").json()
        self.assertEqual(detail["ingredients"][0]["amount_grams"], 300.0)
