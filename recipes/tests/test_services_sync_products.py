"""Tests voor ``sync_recipe_to_products``: welke producten de sync mag raken.

De sync herschrijft ``ingredients_text``, ``allergens`` en de 7 voedingsvelden onvoorwaardelijk.
Dat is prima wanneer de bakker er zelf om vraagt (de knop in het productformulier), maar een
bulk-run mag geen handmatig onderhouden product overschrijven. Vandaar ``only_synced``.
"""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.calc.bereken import stuks_van_de_batch
from recipes.services.sync_products import (
    _build_ingredients_text,
    _build_nutrition,
    echte_achterstand,
    sync_recipe_to_products,
)


class SyncOnlySyncedProductsTests(MadeFlowTestCase):
    """``only_synced`` beschermt producten die de bakker handmatig onderhoudt."""

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Sync Scope Brood", final_weight=Decimal("500")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe, ingredient=self.bloem, percentage=Decimal("100"), is_flour=True
        )
        self.eerder_gesynct = Product.objects.create(
            tenant=self.tenant,
            name="Eerder Gesynct",
            recipe=self.recipe,
            recipe_synced_at=timezone.now(),
        )
        self.handmatig = Product.objects.create(
            tenant=self.tenant,
            name="Handmatig Onderhouden",
            recipe=self.recipe,
            ingredients_text="Door de bakker zelf getypt",
        )

    def test_standaard_raakt_alle_gekoppelde_producten(self) -> None:
        """Bestaand gedrag: de knop in het productformulier synct alles van dit recept."""
        resultaat = sync_recipe_to_products(self.recipe)

        self.assertEqual(resultaat.synced_count, 2)
        self.handmatig.refresh_from_db()
        self.assertNotEqual(self.handmatig.ingredients_text, "Door de bakker zelf getypt")

    def test_only_synced_slaat_het_handmatige_product_over(self) -> None:
        resultaat = sync_recipe_to_products(self.recipe, only_synced=True)

        self.assertEqual(resultaat.synced_count, 1)
        self.assertEqual(resultaat.product_names, ["Eerder Gesynct"])
        self.handmatig.refresh_from_db()
        self.assertEqual(self.handmatig.ingredients_text, "Door de bakker zelf getypt")
        self.assertIsNone(self.handmatig.recipe_synced_at)

    def test_only_synced_zonder_gesynchroniseerd_product_doet_niets(self) -> None:
        self.eerder_gesynct.recipe_synced_at = None
        self.eerder_gesynct.save(update_fields=["recipe_synced_at"])

        resultaat = sync_recipe_to_products(self.recipe, only_synced=True)

        self.assertEqual(resultaat.synced_count, 0)
        self.assertEqual(resultaat.product_names, [])


class EchteAchterstandTests(SyncOnlySyncedProductsTests):
    """``echte_achterstand``: zou "Sync nu" iets veranderen (oranje ronde 10 dec 2026)?"""

    # Alleen de opzet erven; de tests van de ouder draaien daar al.
    test_standaard_raakt_alle_gekoppelde_producten = None  # type: ignore[assignment]
    test_only_synced_slaat_het_handmatige_product_over = None  # type: ignore[assignment]
    test_only_synced_zonder_gesynchroniseerd_product_doet_niets = None  # type: ignore[assignment]

    def test_na_sync_geen_achterstand_eigen_tekst_telt_niet(self) -> None:
        sync_recipe_to_products(self.recipe)
        Product.objects.filter(pk=self.handmatig.pk).update(ingredients_text="Eigen tekst")
        self.eerder_gesynct.refresh_from_db()
        self.handmatig.refresh_from_db()
        self.assertFalse(echte_achterstand(self.eerder_gesynct))
        self.assertFalse(echte_achterstand(self.handmatig))

    def test_allergeen_of_gevolgde_tekst_anders_is_achterstand(self) -> None:
        sync_recipe_to_products(self.recipe)
        Product.objects.filter(pk=self.eerder_gesynct.pk).update(allergens=["milk", "gluten"])
        self.eerder_gesynct.refresh_from_db()
        self.assertTrue(echte_achterstand(self.eerder_gesynct))
        self.handmatig.refresh_from_db()
        Product.objects.filter(pk=self.handmatig.pk).update(
            ingredients_text="oud", recipe_ingredients_text="oud"
        )
        self.handmatig.refresh_from_db()
        self.assertTrue(echte_achterstand(self.handmatig))


class SyncZonderStuksgewichtTests(MadeFlowTestCase):
    """R16a: declaratie en voeding per 100 g hangen niet aan een stuksgewicht.

    Met stuksgewicht rekent de sync zoals voorheen (één stuk); zonder stuksgewicht op de batch
    (tot R16a: declaratie op procenten en geen voeding). Onvolledig blijft None.
    """

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant,
            name="Proefbloem R16a",
            energy_kj=Decimal("1450"),
            fat=Decimal("1.5"),
            saturated_fat=Decimal("0.3"),
            carbohydrates=Decimal("70"),
            sugars=Decimal("1"),
            protein=Decimal("11"),
            salt=Decimal("0"),
        )
        self.water = Ingredient.objects.create(
            tenant=self.tenant,
            name="Proefwater R16a",
            energy_kj=Decimal("0"),
            fat=Decimal("0"),
            saturated_fat=Decimal("0"),
            carbohydrates=Decimal("0"),
            sugars=Decimal("0"),
            protein=Decimal("0"),
            salt=Decimal("0"),
        )

    def _recept(self, naam: str, **velden: object) -> Recipe:
        recept = Recipe.objects.create(tenant=self.tenant, name=naam, input_mode="gram", **velden)
        RecipeIngredient.objects.create(
            recipe=recept,
            ingredient=self.bloem,
            amount_grams=Decimal("1000"),
            percentage=Decimal("100"),
            input_mode="gram",
            is_flour=True,
        )
        RecipeIngredient.objects.create(
            recipe=recept,
            ingredient=self.water,
            amount_grams=Decimal("650"),
            percentage=Decimal("65"),
            input_mode="gram",
            display_order=1,
        )
        return recept

    def test_zonder_stuksgewicht_dezelfde_voeding_en_declaratie_als_met(self) -> None:
        met = self._recept(
            "Met stuk", final_weight=Decimal("825"), default_quantity=2, batch_g=Decimal("1650")
        )
        zonder = self._recept("Zonder stuk", batch_g=Decimal("1650"))

        voeding = _build_nutrition(zonder)
        self.assertIsNotNone(voeding)
        self.assertEqual(voeding, _build_nutrition(met))
        self.assertEqual(_build_ingredients_text(zonder), _build_ingredients_text(met))

    def test_met_stuksgewicht_rekent_zoals_voorheen_op_een_stuk(self) -> None:
        met = self._recept("Met stuk", final_weight=Decimal("825"), default_quantity=2)
        stuk = stuks_van_de_batch(met, 1).nutrition_per_100g
        assert stuk is not None

        voeding = _build_nutrition(met)

        assert voeding is not None
        self.assertEqual(voeding["energy_kj"], stuk.energy_kj)
        self.assertEqual(voeding["protein"], stuk.protein)

    def test_onvolledig_blijft_none(self) -> None:
        self.water.salt = None
        self.water.save(update_fields=["salt"])
        zonder = self._recept("Zonder stuk", batch_g=Decimal("1650"))

        self.assertIsNone(_build_nutrition(zonder))

    def test_zonder_enig_gewicht_geen_voeding_wel_declaratie_op_procenten(self) -> None:
        kaal = Recipe.objects.create(tenant=self.tenant, name="Kaal R16a", input_mode="pct")
        RecipeIngredient.objects.create(
            recipe=kaal, ingredient=self.bloem, percentage=Decimal("100"), is_flour=True
        )

        self.assertIsNone(_build_nutrition(kaal))
        self.assertIn("proefbloem", _build_ingredients_text(kaal).lower())
