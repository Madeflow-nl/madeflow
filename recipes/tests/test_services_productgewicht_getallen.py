"""``zet_productgetallen``: de enige deur voor productgewicht en stuks per batch (COMMIT_R11d)."""

from __future__ import annotations

from decimal import Decimal

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.productgewicht import zet_productgetallen


class ZetProductgetallenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Boterkoek",
            final_weight=Decimal("142.86"),
            batch_g=Decimal("6000"),
            default_quantity=42,
            batch_invoer=True,
            production_loss=0,
            bake_loss=0,
        )
        bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem", category="bloem")
        RecipeIngredient.objects.create(
            recipe=self.recept, ingredient=bloem, amount_grams=Decimal("6000"), percentage=100
        )
        self.koek = Product.objects.create(
            tenant=self.tenant,
            name="Boterkoek",
            sku="ZPG-1",
            vat_category=self.vat_laag,
            recipe=self.recept,
            weight_grams=143,
        )

    def test_v_batch_de_batch_blijft_en_ingevuld_gewicht_blijft_staan(self) -> None:
        """Besluit productowner 10 dec 2026: de batch geeft 1500 g, het product heeft 143 g: de bakker
        kiest (``gewicht_keuzes``); niets verandert stil."""
        gewijzigd = zet_productgetallen(self.koek, stuks_per_batch=4, actor=self.user)
        self.assertEqual(gewijzigd, ["stuks_per_batch"])
        self.assertEqual((self.koek.stuks_per_batch, self.koek.weight_grams), (4, 143))
        self.recept.refresh_from_db()
        self.assertEqual(
            (self.recept.batch_g, self.recept.final_weight), (Decimal("6000"), Decimal("142.86"))
        )
        log = ActivityLog.objects.get(action="product_stuks_per_batch", target_id=self.koek.pk)
        self.assertEqual(log.changes["stuks_per_batch"], [None, 4])

    def test_v_batch_vult_leeg_gewicht(self) -> None:
        Product.objects.filter(pk=self.koek.pk).update(weight_grams=None)
        self.koek.refresh_from_db()
        gewijzigd = zet_productgetallen(self.koek, stuks_per_batch=4, actor=self.user)
        self.assertEqual(gewijzigd, ["stuks_per_batch", "weight_grams"])
        self.assertEqual((self.koek.stuks_per_batch, self.koek.weight_grams), (4, 1500))

    def test_stuks_en_gewicht_samen_het_getypte_gewicht_blijft_een_keuze(self) -> None:
        zet_productgetallen(self.koek, weight_grams=200, stuks_per_batch=4)
        self.koek.refresh_from_db()
        self.assertEqual((self.koek.weight_grams, self.koek.stuks_per_batch), (200, 4))

    def test_alleen_gewicht_zet_het_gewicht_en_raakt_het_recept_niet(self) -> None:
        Recipe.objects.filter(pk=self.recept.pk).update(batch_invoer=False)
        self.assertEqual(zet_productgetallen(self.koek, weight_grams=180), ["weight_grams"])
        self.koek.refresh_from_db()
        self.recept.refresh_from_db()
        self.assertEqual(self.koek.weight_grams, 180)
        self.assertEqual(self.recept.final_weight, Decimal("142.86"))

    def test_per_stuk_volgt_het_gewicht_de_stuks_niet(self) -> None:
        Recipe.objects.filter(pk=self.recept.pk).update(batch_invoer=False)
        self.koek.refresh_from_db()
        self.assertEqual(zet_productgetallen(self.koek, stuks_per_batch=4), ["stuks_per_batch"])
        self.koek.refresh_from_db()
        self.assertEqual(self.koek.weight_grams, 143)

    def test_ongezet_of_gelijk_raakt_niets(self) -> None:
        voor = Product.objects.get(pk=self.koek.pk).updated_at
        self.assertEqual(zet_productgetallen(self.koek), [])
        self.assertEqual(zet_productgetallen(self.koek, weight_grams=143), [])
        self.assertEqual(Product.objects.get(pk=self.koek.pk).updated_at, voor)

    def test_leeg_mag_nul_niet(self) -> None:
        zet_productgetallen(self.koek, stuks_per_batch=4)
        zet_productgetallen(self.koek, stuks_per_batch=None)
        self.koek.refresh_from_db()
        self.assertIsNone(self.koek.stuks_per_batch)
        for stuks in (0, -1):
            with self.assertRaises(ValueError):
                zet_productgetallen(self.koek, stuks_per_batch=stuks)
        self.koek.refresh_from_db()
        self.assertIsNone(self.koek.stuks_per_batch)

    def test_product_zonder_recept(self) -> None:
        los = Product.objects.create(tenant=self.tenant, name="Los", sku="ZPG-2")
        self.assertEqual(
            zet_productgetallen(los, weight_grams=80, stuks_per_batch=3),
            ["weight_grams", "stuks_per_batch"],
        )
        los.refresh_from_db()
        self.assertEqual((los.weight_grams, los.stuks_per_batch), (80, 3))
