"""Etiket en webshop lopen achter: ook via geneste subrecepten (koude blik 9453906d4, middel 4)."""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase

from alerts.models import Alert
from core.models import Tenant
from core.test_base import TwoTenantTestCase
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.sync_detection import check_stale_products


class GenesteSubreceptenTest(TestCase):
    """Koude blik 9453906d4, middel 4: een wijziging in een subrecept (op elk niveau) maakt de
    producten van het recept erboven verouderd, ook in de nachtcontrole."""

    def setUp(self) -> None:
        from recipes.models import RecipeComposition

        self.tenant = Tenant.load()
        self.spijs = Recipe.objects.create(tenant=self.tenant, name="SyncDet Spijs")
        self.speculaas = Recipe.objects.create(tenant=self.tenant, name="SyncDet Speculaas")
        self.zakje = Recipe.objects.create(tenant=self.tenant, name="SyncDet Zakje")
        RecipeComposition.objects.create(
            parent_recipe=self.speculaas, child_recipe=self.spijs, amount_grams=Decimal("100")
        )
        RecipeComposition.objects.create(
            parent_recipe=self.zakje, child_recipe=self.speculaas, amount_grams=Decimal("200")
        )
        self.amandel = Ingredient.objects.create(tenant=self.tenant, name="SyncDet Amandel")
        RecipeIngredient.objects.create(
            recipe=self.spijs, ingredient=self.amandel, percentage=Decimal("100")
        )
        from django.utils import timezone

        self.product = Product.objects.create(
            tenant=self.tenant,
            name="SyncDet Zakje",
            recipe=self.zakje,
            recipe_synced_at=timezone.now(),
        )

    def test_ingredient_van_een_genest_subrecept_gewijzigd(self) -> None:
        self.assertEqual(check_stale_products(self.zakje), [])
        self.amandel.allergens = ["nuts"]
        self.amandel.save()
        self.assertEqual(check_stale_products(self.zakje), [self.product])

    def test_genest_subrecept_zelf_opgeslagen(self) -> None:
        self.spijs.save()
        self.assertEqual(check_stale_products(self.zakje), [self.product])

    def test_melden_gaat_alle_niveaus_omhoog(self) -> None:
        from recipes.services.sync_detection import meld_verouderde_producten

        self.spijs.save()
        meld_verouderde_producten(self.spijs, self.tenant)
        self.assertTrue(
            Alert.objects.filter(
                tenant=self.tenant, alert_type="recipe_changed", related_object_id=self.zakje.pk
            ).exists()
        )

    def test_alle_gebruikers_van_alle_niveaus_omhoog(self) -> None:
        from recipes.services.recept_subrecept import alle_gebruikers_van, gebruikers_van

        self.assertEqual(gebruikers_van(self.spijs), [self.speculaas])
        self.assertEqual(alle_gebruikers_van(self.spijs), [self.speculaas, self.zakje])
        self.assertEqual(alle_gebruikers_van(self.zakje), [])


class AllergenenAutomatischTest(GenesteSubreceptenTest):
    """Besluit productowner 10 dec 2026 ("1a"): een allergeen erbij in een subrecept staat meteen op
    etiket en webshop van elk product dat het (genest) gebruikt, zonder synchroniseerknop."""

    def setUp(self) -> None:
        super().setUp()
        self.speculaas_product = Product.objects.create(
            tenant=self.tenant, name="SyncDet Speculaas", recipe=self.speculaas, allergens=[]
        )

    def test_allergeen_op_ingredient_van_genest_subrecept(self) -> None:
        from recipes.services.ingredient_crud import update_ingredient

        update_ingredient(self.amandel, self.tenant, allergens=["nuts"])
        self.product.refresh_from_db()
        self.speculaas_product.refresh_from_db()
        self.assertEqual(self.product.allergens, ["nuts"])
        self.assertEqual(self.speculaas_product.allergens, ["nuts"])

    def test_ingredient_erbij_in_subrecept_en_opslaan(self) -> None:
        from recipes.services.sync_detection import meld_verouderde_producten

        sesam = Ingredient.objects.create(
            tenant=self.tenant, name="SyncDet Sesam", allergens=["sesame"]
        )
        RecipeIngredient.objects.create(
            recipe=self.spijs, ingredient=sesam, percentage=Decimal("5")
        )
        meld_verouderde_producten(self.spijs, self.tenant)
        self.product.refresh_from_db()
        self.assertEqual(self.product.allergens, ["sesame"])

    def test_declaratie_volgt_een_nieuw_allergeen_zonder_sync(self) -> None:
        """Bakkersproef 10 dec 2026 (6): sesam in een genest subrecept stond wel bij de allergenen
        van het product, niet in de declaratie, en de webshop toont alleen de declaratie."""
        from recipes.services.sync_detection import meld_verouderde_producten
        from recipes.services.sync_products import _build_ingredients_text

        # De tekst die het recept maakte (een eigen tekst blijft staan, koude blik 69e148947 M1).
        self.product.ingredients_text = _build_ingredients_text(self.zakje)
        self.product.recipe_ingredients_text = self.product.ingredients_text
        self.product.save(update_fields=["ingredients_text", "recipe_ingredients_text"])
        handwerk = Product.objects.create(
            tenant=self.tenant,
            name="SyncDet Zakje handwerk",
            recipe=self.zakje,
            ingredients_text="eigen tekst van de bakker",
        )
        sesam = Ingredient.objects.create(
            tenant=self.tenant, name="SyncDet Sesam", allergens=["sesame"]
        )
        RecipeIngredient.objects.create(
            recipe=self.spijs, ingredient=sesam, percentage=Decimal("5")
        )
        meld_verouderde_producten(self.spijs, self.tenant)
        self.product.refresh_from_db()
        handwerk.refresh_from_db()
        self.assertIn("sesam", self.product.ingredients_text.lower())
        # Nooit gesynchroniseerd met eigen tekst: handwerk blijft, het allergeen komt er wel bij.
        self.assertEqual(handwerk.ingredients_text, "eigen tekst van de bakker")
        self.assertEqual(handwerk.allergens, ["sesame"])

    def test_alleen_erbij_nooit_eraf(self) -> None:
        from recipes.services.sync_products import allergenen_bijwerken

        self.product.allergens = ["milk"]
        self.product.save()
        self.amandel.allergens = ["nuts"]
        self.amandel.save()
        self.assertEqual(allergenen_bijwerken(self.spijs), ["SyncDet Speculaas", "SyncDet Zakje"])
        self.product.refresh_from_db()
        self.assertEqual(self.product.allergens, ["milk", "nuts"])
        self.assertEqual(allergenen_bijwerken(self.spijs), [])

    def test_zeker_allergeen_weghalen_blijft_geweigerd(self) -> None:
        from recipes.services.ingredient_crud import update_ingredient

        notenmix = Ingredient.objects.create(
            tenant=self.tenant, name="Notenmix", allergens=["nuts"]
        )
        with self.assertRaises(ValueError):
            update_ingredient(notenmix, self.tenant, allergens=[])
        notenmix.refresh_from_db()
        self.assertEqual(notenmix.allergens, ["nuts"])


class DeclaratieVolgtTest(TestCase):
    """Wanneer volgt de declaratie het recept? Alleen leeg, of precies de tekst die MadeFlow laatst
    schreef (besluit productowner 10 dec 2026, "2a"; koude blik 69e148947 M1 en 4d75c0e1a H1)."""

    def test_onthouden_tekst_niet_geraden(self) -> None:
        from types import SimpleNamespace

        from recipes.services.sync_products import _declaratie_volgt

        geschreven = "desem (tarwebloem, water), zout"
        for tekst, onthouden, volgt in (
            ("", None, True),
            (geschreven, geschreven, True),
            # Een naam van het recept eruit gehaald of erbij: de bakker veranderde de tekst.
            ("desem (tarwebloem, water)", geschreven, False),
            # Zonder onthouden tekst geen gok, ook niet als hij op het recept lijkt.
            (geschreven, None, False),
            ("*biologische* tarwebloem (NL), zeezout. Bevat: gluten.", geschreven, False),
        ):
            with self.subTest(tekst=tekst, onthouden=onthouden):
                product = SimpleNamespace(ingredients_text=tekst, recipe_ingredients_text=onthouden)
                self.assertEqual(_declaratie_volgt(product), volgt)


class LegDeclaratieVastTest(TwoTenantTestCase):
    """Koude blik 4d75c0e1a, H1: de tekst uit de synchroniseerknop telt als geschreven door MadeFlow.

    Op d13db0f7f faalde deze toets altijd, ook los: hij zette de tekst alleen in het geheugen en
    laadde het product na ``leg_declaratie_vast`` opnieuw (de oude tekst kwam terug). Nu bewaart
    hij de tekst eerst, zoals het productformulier doet."""

    def test_alleen_de_tekst_van_het_recept(self) -> None:
        from recipes.services.sync_products import _build_ingredients_text, leg_declaratie_vast

        recept = Recipe.objects.create(tenant=self.tenant, name="LDV brood")
        bloem = Ingredient.objects.create(tenant=self.tenant, name="LDV bloem")
        RecipeIngredient.objects.create(recipe=recept, ingredient=bloem, percentage=Decimal("100"))
        product = Product.objects.create(
            tenant=self.tenant, name="LDV", recipe=recept, ingredients_text="eigen tekst"
        )
        leg_declaratie_vast(product)
        product.refresh_from_db()
        self.assertIsNone(product.recipe_ingredients_text)
        product.ingredients_text = _build_ingredients_text(recept)
        product.save(update_fields=["ingredients_text"])
        leg_declaratie_vast(product)
        product.refresh_from_db()
        self.assertEqual(product.recipe_ingredients_text, product.ingredients_text)
