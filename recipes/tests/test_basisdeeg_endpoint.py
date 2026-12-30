"""Tests voor de in-place link/ontkoppel basisdeeg-endpoints (COMMIT_7, spoor 2).

Buitendeur = BasisdeegLinkSerializer (nette 400); service = fail-closed vangnet
(ADR-0002). De endpoints hangen de bestaande, geteste service
`link_basisdeeg`/`ontkoppel_basisdeeg` aan een URL.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.test import Client
from django.urls import reverse

from core.test_base import TwoTenantTestCase
from recipes.constants import ComponentRole
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeComposition,
    RecipeIngredient,
)
from recipes.services.recipe_calc import calculate


class BasisdeegEndpointTests(TwoTenantTestCase):
    """Link + ontkoppel basisdeeg via de DRF-buitendeur."""

    def setUp(self) -> None:
        super().setUp()

        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")

        # Bron-deeg (volledig recept met eigen ingredienten)
        self.spelt_deeg = Recipe.objects.create(
            tenant=self.tenant,
            name="Spelt Volkoren Deeg",
            final_weight=Decimal("900"),
        )
        RecipeIngredient.objects.create(
            recipe=self.spelt_deeg,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.spelt_deeg,
            ingredient=self.water,
            percentage=Decimal("65"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.spelt_deeg,
            ingredient=self.zout,
            percentage=Decimal("2"),
            input_mode="pct",
            is_flour=False,
            display_order=2,
        )

        # Lege wrapper (nog geen koppeling)
        self.wrapper = Recipe.objects.create(
            tenant=self.tenant,
            name="Stokbrood",
            final_weight=Decimal("900"),
        )

    def _link_url(self, recipe_id: int) -> str:
        return reverse("recipes:api_recipe_link_basisdeeg", args=[recipe_id])

    def _ontkoppel_url(self, recipe_id: int) -> str:
        return reverse("recipes:api_recipe_ontkoppel_basisdeeg", args=[recipe_id])

    def _post(self, url: str, payload: dict[str, Any] | None = None) -> Any:
        return self.client.post(
            url,
            data=json.dumps(payload or {}),
            content_type="application/json",
        )

    # --- link: happy paths ---

    def test_link_rest_gewicht_default(self) -> None:
        """Default-modus rest-gewicht maakt role=basisdeeg met percentage=None."""
        resp = self._post(self._link_url(self.wrapper.id), {"source_recipe_id": self.spelt_deeg.id})

        self.assertEqual(resp.status_code, 200)
        comp = self.wrapper.components.get(role=ComponentRole.BASISDEEG)
        self.assertEqual(comp.child_recipe_id, self.spelt_deeg.id)
        self.assertIsNone(comp.percentage)

    def test_link_strips_eigen_deeg_geen_dubbel(self) -> None:
        """Een recept met eigen deeg koppelen strijkt dat eigen deeg weg (anti-dubbeltel).

        Dit is de echte editor-casus: een al-geimporteerd, vol recept dat je in-place tot
        variant maakt. Voorheen plakte de koppeling het basisdeeg er bovenop -> dubbel.
        """
        vol_recept = Recipe.objects.create(
            tenant=self.tenant, name="Vol Recept", final_weight=Decimal("900")
        )
        RecipeIngredient.objects.create(
            recipe=vol_recept,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=vol_recept,
            ingredient=self.water,
            percentage=Decimal("65"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        self.assertEqual(vol_recept.recipe_ingredients.count(), 2)

        resp = self._post(self._link_url(vol_recept.id), {"source_recipe_id": self.spelt_deeg.id})

        self.assertEqual(resp.status_code, 200)
        vol_recept.refresh_from_db()
        # Eigen deeg-ingredienten weg, precies een rest-gewicht-basisdeeg, geen dubbel
        self.assertEqual(vol_recept.recipe_ingredients.count(), 0)
        self.assertEqual(vol_recept.components.filter(role=ComponentRole.BASISDEEG).count(), 1)
        bd = vol_recept.components.get(role=ComponentRole.BASISDEEG)
        self.assertIsNone(bd.percentage)

    def test_link_reconciliatie_behouden(self) -> None:
        """Na rest-gewicht-link rekent de wrapper identiek aan het losse bron-deeg (C5)."""
        self._post(self._link_url(self.wrapper.id), {"source_recipe_id": self.spelt_deeg.id})

        wrapper_result = calculate(recipe=self.wrapper, quantity=10, stuksgewicht=Decimal("900"))
        standalone = calculate(recipe=self.spelt_deeg, quantity=10, stuksgewicht=Decimal("900"))
        self.assertEqual(wrapper_result.total_dough_weight, standalone.total_dough_weight)
        self.assertEqual(wrapper_result.totals_per_ingredient, standalone.totals_per_ingredient)

    # --- link: buitendeur-validatie (nette 400) ---

    def test_link_missing_source_400(self) -> None:
        """Ontbrekend bron-recept-id -> 400 (buitendeur)."""
        resp = self._post(self._link_url(self.wrapper.id), {})
        self.assertEqual(resp.status_code, 400)

    def test_link_percentage_mode_zonder_percentage_400(self) -> None:
        """Percentage-modus zonder percentage-waarde -> 400 (buitendeur)."""
        resp = self._post(
            self._link_url(self.wrapper.id),
            {"source_recipe_id": self.spelt_deeg.id, "mode": "percentage"},
        )
        self.assertEqual(resp.status_code, 400)

    def test_link_invalid_json_400(self) -> None:
        """Niet-JSON body -> 400."""
        resp = self.client.post(
            self._link_url(self.wrapper.id),
            data="geen json",
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    # --- link: misbruikscenario's (service-vangnet) ---

    def test_link_al_basisdeeg_400(self) -> None:
        """Recept met al een basisdeeg -> nette 400."""
        self._post(self._link_url(self.wrapper.id), {"source_recipe_id": self.spelt_deeg.id})
        ander = Recipe.objects.create(
            tenant=self.tenant, name="Ander Deeg", final_weight=Decimal("800")
        )
        resp = self._post(self._link_url(self.wrapper.id), {"source_recipe_id": ander.id})
        self.assertEqual(resp.status_code, 400)

    def test_link_circulair_400(self) -> None:
        """Circulaire koppeling -> 400."""
        self._post(self._link_url(self.wrapper.id), {"source_recipe_id": self.spelt_deeg.id})
        resp = self._post(self._link_url(self.spelt_deeg.id), {"source_recipe_id": self.wrapper.id})
        self.assertEqual(resp.status_code, 400)

    def test_link_zelf_400(self) -> None:
        """Recept == bron -> 400."""
        resp = self._post(self._link_url(self.wrapper.id), {"source_recipe_id": self.wrapper.id})
        self.assertEqual(resp.status_code, 400)

    def test_link_cross_tenant_source_404(self) -> None:
        """Bron-recept van een andere tenant -> 404 (tenant-isolatie)."""
        other_recipe = Recipe.objects.create(
            tenant=self.other_tenant,
            name="Vreemd Deeg",
            final_weight=Decimal("900"),
        )
        resp = self._post(self._link_url(self.wrapper.id), {"source_recipe_id": other_recipe.id})
        self.assertEqual(resp.status_code, 404)

    def test_link_onbekend_recept_404(self) -> None:
        """Doel-recept buiten tenant/bestaat niet -> 404."""
        resp = self._post(self._link_url(999999), {"source_recipe_id": self.spelt_deeg.id})
        self.assertEqual(resp.status_code, 404)

    def test_link_anoniem_geweigerd(self) -> None:
        """Niet-ingelogde caller -> geen toegang (redirect naar login)."""
        anon = Client()
        resp = anon.post(
            self._link_url(self.wrapper.id),
            data=json.dumps({"source_recipe_id": self.spelt_deeg.id}),
            content_type="application/json",
        )
        self.assertIn(resp.status_code, (302, 401, 403))
        self.assertFalse(self.wrapper.components.filter(role=ComponentRole.BASISDEEG).exists())

    # --- ontkoppel ---

    def test_ontkoppel_materialiseert_rijen(self) -> None:
        """Ontkoppel materialiseert de bron-ingredienten als eigen rijen + verwijdert de link."""
        self._post(self._link_url(self.wrapper.id), {"source_recipe_id": self.spelt_deeg.id})

        resp = self._post(self._ontkoppel_url(self.wrapper.id))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(self.wrapper.components.filter(role=ComponentRole.BASISDEEG).exists())
        ing_names = set(self.wrapper.recipe_ingredients.values_list("ingredient__name", flat=True))
        self.assertIn("Tarwebloem", ing_names)

    def test_ontkoppel_zonder_basisdeeg_400(self) -> None:
        """Ontkoppel op een recept zonder basisdeeg -> nette 400."""
        resp = self._post(self._ontkoppel_url(self.wrapper.id))
        self.assertEqual(resp.status_code, 400)

    def test_ontkoppel_cross_tenant_404(self) -> None:
        """Ontkoppel op een recept van een andere tenant -> 404."""
        other_recipe = Recipe.objects.create(
            tenant=self.other_tenant,
            name="Vreemd Deeg",
            final_weight=Decimal("900"),
        )
        resp = self._post(self._ontkoppel_url(other_recipe.id))
        self.assertEqual(resp.status_code, 404)

    def test_ontkoppel_anoniem_geweigerd(self) -> None:
        """Niet-ingelogde caller -> geen toegang."""
        RecipeComposition.objects.create(
            parent_recipe=self.wrapper,
            child_recipe=self.spelt_deeg,
            role=ComponentRole.BASISDEEG,
            percentage=Decimal("100"),
            display_order=0,
        )
        anon = Client()
        resp = anon.post(self._ontkoppel_url(self.wrapper.id))
        self.assertIn(resp.status_code, (302, 401, 403))
        self.assertTrue(self.wrapper.components.filter(role=ComponentRole.BASISDEEG).exists())
