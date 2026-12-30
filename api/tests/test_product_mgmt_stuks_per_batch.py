"""Productveld "stuks per batch" via de product-API (PLAN_RECEPT_STUK_OF_BATCH deel A)."""

from __future__ import annotations

from api.tests._base import ProductAPITestBase, _url
from products.models import Product
from recipes.models import Recipe


class ProductStuksPerBatchTests(ProductAPITestBase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Recipe.objects.create(
            tenant=self.tenant, name="Boterkoek", batch_invoer=True, default_quantity=42
        )
        self.koek = Product.objects.create(
            tenant=self.tenant,
            name="Boterkoek rond",
            vat_category=self.vat_laag,
            recipe=self.recept,
        )

    def test_lezen_en_schrijven(self) -> None:
        data = self.api.get(_url(self.koek.pk)).json()
        self.assertIsNone(data["stuks_per_batch"])
        self.assertEqual(data["recept_per_batch"], {"aantal": 42})
        response = self.api.patch(_url(self.koek.pk), {"stuks_per_batch": 4}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.koek.refresh_from_db()
        self.assertEqual(self.koek.stuks_per_batch, 4)
        self.api.patch(_url(self.koek.pk), {"stuks_per_batch": None}, format="json")
        self.koek.refresh_from_db()
        self.assertIsNone(self.koek.stuks_per_batch)

    def test_nul_geweigerd(self) -> None:
        response = self.api.patch(_url(self.koek.pk), {"stuks_per_batch": 0}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_variant_ziet_het_recept_van_de_ouder(self) -> None:
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Boterkoek",
            variant_name="Klein",
            parent=self.koek,
            vat_category=self.vat_laag,
        )
        self.assertEqual(self.api.get(_url(variant.pk)).json()["recept_per_batch"], {"aantal": 42})

    def test_recept_per_stuk_of_geen_recept(self) -> None:
        Recipe.objects.filter(pk=self.recept.pk).update(batch_invoer=False)
        self.assertIsNone(self.api.get(_url(self.koek.pk)).json()["recept_per_batch"])
        los = Product.objects.create(tenant=self.tenant, name="Los", vat_category=self.vat_laag)
        self.assertIsNone(self.api.get(_url(los.pk)).json()["recept_per_batch"])


class ProductVolgtReceptversieTests(ProductAPITestBase):
    """Receptversies aan: gewicht en stuks per batch alleen in een proef (B+C, 6 dec 2026)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        self.recept = Recipe.objects.create(
            tenant=self.tenant, name="Boterkoek", batch_invoer=True, default_quantity=42
        )
        self.koek = Product.objects.create(
            tenant=self.tenant,
            name="Boterkoek rond",
            vat_category=self.vat_laag,
            recipe=self.recept,
            stuks_per_batch=4,
            weight_grams=350,
        )

    def test_wijzigen_geweigerd_met_melding(self) -> None:
        for veld, waarde in (("weight_grams", 400), ("stuks_per_batch", 5)):
            response = self.api.patch(_url(self.koek.pk), {veld: waarde}, format="json")
            self.assertEqual(response.status_code, 400, response.content)
            self.assertIn("proef", str(response.json()))
        self.koek.refresh_from_db()
        self.assertEqual((self.koek.weight_grams, self.koek.stuks_per_batch), (350, 4))

    def test_zelfde_getal_meesturen_mag_en_volgt_recept_staat_in_het_antwoord(self) -> None:
        response = self.api.patch(
            _url(self.koek.pk),
            {"weight_grams": 350, "stuks_per_batch": 4, "name": "Boterkoek groot"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()["volgt_recept"])

    def test_ontkoppelen_en_eigen_gewicht_in_een_keer(self) -> None:
        # Klikproef 11 dec 2026, punt 11: na Ontkoppelen is het gewicht te typen; opslaan
        # bewaart dan het getypte gewicht zonder recept.
        response = self.api.patch(
            _url(self.koek.pk), {"recipe": None, "weight_grams": 400}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.koek.refresh_from_db()
        self.assertEqual((self.koek.recipe_id, self.koek.weight_grams), (None, 400))
        self.assertFalse(response.json()["volgt_recept"])

    def test_variant_volgt_het_recept_van_de_ouder(self) -> None:
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Boterkoek",
            variant_name="Klein",
            parent=self.koek,
            vat_category=self.vat_laag,
            weight_grams=100,
        )
        response = self.api.patch(_url(variant.pk), {"weight_grams": 120}, format="json")
        self.assertEqual(response.status_code, 400, response.content)

    def test_zonder_receptversies_of_zonder_recept_vrij(self) -> None:
        los = Product.objects.create(tenant=self.tenant, name="Los", vat_category=self.vat_laag)
        self.assertFalse(self.api.get(_url(los.pk)).json()["volgt_recept"])
        self.assertEqual(
            self.api.patch(_url(los.pk), {"weight_grams": 80}, format="json").status_code, 200
        )
        self.tenant.receptversies_aan = False
        self.tenant.save(update_fields=["receptversies_aan"])
        response = self.api.patch(_url(self.koek.pk), {"weight_grams": 400}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
