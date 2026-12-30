"""Het detail-antwoord van een versie of proef uit haar snapshot, zonder te schrijven (R14e).

Hetzelfde antwoord als herstellen en terugdraaien (``versie_op_de_oude_weg``), zonder één
INSERT, UPDATE of DELETE, met minder query's.
"""

from __future__ import annotations

import copy
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

from django.db import connection
from django.test.utils import CaptureQueriesContext

from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeCategory
from recipes.services.recept_proef import bewaar_proef, maak_proef
from recipes.services.recept_versie_dag import versie_op_de_oude_weg
from recipes.services.versie_lezen import Lezer, _gebruikt, versie_detail
from recipes.tests.test_services_rekenblad_proef import ProefBasis
from recipes.tests.test_services_rekenblad_versie_geheugen import _schrijft
from recipes.views.recipe_read import build_recipe_detail_payload, recipe_detail_queryset


def _oude_weg(versie: Any) -> dict[str, Any]:
    """Het detail zoals vóór R14e: herstellen in de tabellen, lezen, terugdraaien."""

    def lees() -> dict[str, Any]:
        recipe = recipe_detail_queryset().get(pk=versie.recipe_id)
        return build_recipe_detail_payload(recipe, recipe.tenant)

    return versie_op_de_oude_weg(versie, lees)


def _nieuw(versie: Any) -> dict[str, Any]:
    recipe = recipe_detail_queryset().get(pk=versie.recipe_id)
    return versie_detail(recipe, recipe.tenant, versie)


def _zonder_tijdelijke_ids(payload: dict[str, Any], live: set[int]) -> dict[str, Any]:
    """Wat de oude weg alleen binnen de teruggedraaide transactie had: ids van rijen die herstel
    nieuw maakte (die bestonden daarna niet meer), en het tijdstip van die opslag."""
    uit = copy.deepcopy(payload)
    uit.pop("updated_at")
    for regels in [uit["ingredients"], *(c["ingredients"] for c in uit["components"])]:
        for r in regels:
            r["regel_id"] = r["regel_id"] if r["regel_id"] in live else None
    for stappen in [uit["preparation_steps"], *(c["preparation_steps"] for c in uit["components"])]:
        for s in stappen:
            s.pop("id")
    for c in uit["components"]:
        c.pop("koppel_id")
    for genest in uit["nested_compositions"]:
        for r in genest["ingredients"]:
            r.pop("regel_id")
    return uit


class VersieLezenTests(ProefBasis):
    maxDiff = None

    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="V-brood heel", recipe=self.brood, weight_grams=800
        )

    def _proef(self, **structuur: Any) -> Any:
        proef = maak_proef(self.brood, "meer water")
        bewaar_proef(
            proef,
            {**self._structuur("78", desem_water="600"), **structuur},
            {"batch_g": Decimal("7000")},
            producten=[{"product_id": self.product.pk, "weight_grams": 750}],
        )
        return proef

    def _gelijk(self, versie: Any) -> dict[str, Any]:
        from recipes.models import RecipeIngredient

        live = set(RecipeIngredient.objects.values_list("pk", flat=True))
        nieuw = _nieuw(versie)
        self.assertEqual(
            _zonder_tijdelijke_ids(nieuw, live), _zonder_tijdelijke_ids(_oude_weg(versie), live)
        )
        return nieuw

    def test_proef_met_kindproef_geeft_hetzelfde_antwoord_als_herstellen(self) -> None:
        nieuw = self._gelijk(self._proef())

        water = next(i for i in nieuw["ingredients"] if i["name"] == "V-water")
        self.assertEqual(water["percentage"], 78.0)
        # R16e: de getypte batch 7000 g; het stuk volgt (7000 x 0,85 x 0,90 / 10).
        self.assertEqual(nieuw["final_weight"], "535.50")
        desem = nieuw["components"][0]
        # Getypt is 600 g desemwater (blijft 600); het procent is afgeleid uit de geschaalde,
        # op 0,01 g afgeronde grammen van de desem in het brood: 120,0006, het scherm toont 120 %.
        self.assertAlmostEqual(
            next(i for i in desem["ingredients"] if i["name"] == "V-water")["percentage"],
            120.0,
            places=2,
        )

    def test_regels_dragen_het_id_van_de_live_rij(self) -> None:
        nieuw = _nieuw(self._proef())

        ids = {i["regel_id"] for i in nieuw["ingredients"]}
        self.assertEqual(ids, set(self.brood.recipe_ingredients.values_list("pk", flat=True)))

    def test_nieuwe_regel_categorie_en_stappen_komen_uit_de_snapshot(self) -> None:
        Ingredient.objects.create(tenant=self.tenant, name="V-zout")
        categorie = RecipeCategory.objects.create(tenant=self.tenant, name="V-broden")
        proef = self._proef(
            preparation_steps=[
                {"instruction": "Kneden", "duration_minutes": 12},
                {"instruction": "Rijzen", "duration_minutes": 60},
            ],
        )
        proef.snapshot["recept"]["category_id"] = categorie.pk
        proef.snapshot["regels"].append(
            {
                **proef.snapshot["regels"][1],
                "ingredient_id": Ingredient.objects.get(name="V-zout").pk,
                "naam": "V-zout",
                "percentage": "2.00",
                "display_order": 2,
            }
        )
        proef.save(update_fields=["snapshot"])

        nieuw = self._gelijk(proef)

        self.assertEqual(nieuw["category"], "V-broden")
        self.assertEqual(
            [s["instruction"] for s in nieuw["preparation_steps"]], ["Kneden", "Rijzen"]
        )
        zout = next(i for i in nieuw["ingredients"] if i["name"] == "V-zout")
        self.assertLess(zout["regel_id"], 0)  # zoals in het rekenblad van de versie

    def test_productgewicht_komt_uit_de_versie(self) -> None:
        nieuw = _nieuw(self._proef())

        self.assertEqual(nieuw["linked_products"][0]["weight_grams"], 750)
        self.product.refresh_from_db()
        self.assertEqual(self.product.weight_grams, 800)

    def test_geen_schrijfquery_en_minder_queries_dan_herstellen(self) -> None:
        proef = self._proef()
        with CaptureQueriesContext(connection) as oud:
            _oude_weg(proef)

        with CaptureQueriesContext(connection) as nieuw:
            _nieuw(proef)

        self.assertEqual(_schrijft(nieuw.captured_queries), [])
        self.assertLess(len(nieuw.captured_queries), len(oud.captured_queries))

    def test_versie_in_gebruik_is_het_live_antwoord(self) -> None:
        from recipes.services.recept_proef import versie_in_gebruik

        versie = versie_in_gebruik(self.brood)
        live = build_recipe_detail_payload(
            recipe_detail_queryset().get(pk=self.brood.pk), self.tenant
        )

        self.assertEqual(_nieuw(versie), live)

    def test_niet_eenduidig_deeg_leest_op_de_oude_weg(self) -> None:
        # Een leeg deeg is ook op de snapshot niet eenduidig (eigenaar R7c): de terugval.
        self.desem.recipe_ingredients.all().delete()
        self.brood.recipe_ingredients.all().delete()
        proef = maak_proef(self.brood, "leeg")
        # R16g: het stuk alleen is geen andere stand (G8); het aantal wel.
        proef.snapshot["recept"]["default_quantity"] = 12
        proef.save(update_fields=["snapshot"])

        nieuw, oud = _nieuw(proef), _oude_weg(proef)
        self.assertEqual(nieuw.pop("updated_at") is not None, oud.pop("updated_at") is not None)
        self.assertEqual(nieuw, oud)
        self.assertEqual(nieuw["default_quantity"], 12)

    def test_live_recept_blijft_onaangeroerd(self) -> None:
        proef = self._proef()
        voor = build_recipe_detail_payload(
            recipe_detail_queryset().get(pk=self.brood.pk), self.tenant
        )

        _nieuw(proef)

        na = build_recipe_detail_payload(
            recipe_detail_queryset().get(pk=self.brood.pk), self.tenant
        )
        self.assertEqual(voor, na)
        self.assertEqual(Recipe.objects.get(pk=self.brood.pk).final_weight, Decimal("650.00"))


class GebruiktAndereBakkerijTests(ProefBasis):
    """``_gebruikt`` telt alleen ouders uit de eigen bakkerij, ook als een stand-id van een
    andere bakkerij komt."""

    def test_stand_van_een_andere_bakkerij_telt_niet_mee(self) -> None:
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd brood")
        eigen = Recipe.objects.create(tenant=self.tenant, name="V-ander brood")
        koppel = SimpleNamespace(child_recipe_id=self.desem.pk)
        lezer = cast(Lezer, SimpleNamespace(koppels=lambda _recept: [(koppel, None)]))

        uit = _gebruikt(lezer, self.brood, [self.desem.pk], {vreemd.pk: None, eigen.pk: None})

        # Het brood zelf (live koppel) en het eigen andere brood (stand); het vreemde niet.
        self.assertEqual(uit, {self.desem.pk: 2})
