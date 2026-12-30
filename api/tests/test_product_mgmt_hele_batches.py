"""Hele batches via het productscherm (COMMIT_R14a): de schrijver kiest, de API zet het niet.

Koppelen (nieuw product met recept, variant onder een ouder met recept, productkopie met recept)
legt de keuze één keer vast voor dat product; de andere producten van het recept blijven.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib import admin

from api.tests._base import ProductAPITestBase, _url
from products.models import Product
from recipes.models import Recipe
from recipes.services.productgewicht import kies_hele_batches


class HeleBatchesViaDeAPITests(ProductAPITestBase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Boterkoek",
            final_weight=Decimal("142.86"),
            default_quantity=42,
            batch_invoer=True,
        )
        self.koek = Product.objects.create(
            tenant=self.tenant,
            name="Boterkoek",
            sku="R14A-API-1",
            vat_category=self.vat_laag,
            recipe=self.recept,
            weight_grams=143,
        )
        kies_hele_batches(self.koek)

    def _nieuw(self, **velden: object) -> Product:
        response = self.api.post(
            _url(), {"vat_category": self.vat_laag.pk, **velden}, format="json"
        )
        self.assertEqual(response.status_code, 201, response.content)
        return Product.objects.get(pk=response.json()["id"])

    def test_nieuw_product_aan_het_recept_laat_het_eerste_staan(self) -> None:
        # Zonder gewicht vraagt koppelen per batch de stuks (productowner 9 dec, "1a"); hier een gewicht.
        tweede = self._nieuw(
            name="Boterkoek rond", sku="R14A-API-2", recipe=self.recept.pk, weight_grams=300
        )
        self.koek.refresh_from_db()
        self.assertEqual((self.koek.hele_batches, tweede.hele_batches), (True, False))

    def test_hele_batches_meesturen_wordt_genegeerd(self) -> None:
        per_stuk = Recipe.objects.create(tenant=self.tenant, name="Per stuk", batch_invoer=False)
        product = self._nieuw(
            name="Brood", sku="R14A-API-3", recipe=per_stuk.pk, weight_grams=800, hele_batches=True
        )
        self.assertFalse(product.hele_batches)
        response = self.api.patch(_url(self.koek.pk), {"hele_batches": False}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.koek.refresh_from_db()
        self.assertTrue(self.koek.hele_batches)

    def test_variant_en_kopie_wisselen_het_eerste_product_niet(self) -> None:
        variant = self._nieuw(
            name="Boterkoek", variant_name="Klein", sku="R14A-API-4", parent=self.koek.pk
        )
        data = self.api.post(
            _url(self.koek.pk, "duplicate"), {"copy_recipe": True}, format="json"
        ).json()
        kopie = Product.objects.get(pk=data["id"])
        self.koek.refresh_from_db()
        variant.refresh_from_db()
        self.assertEqual(
            (self.koek.hele_batches, variant.hele_batches, kopie.hele_batches),
            (True, False, False),
        )

    def test_ontkoppelen_zet_het_veld_uit(self) -> None:
        response = self.api.patch(_url(self.koek.pk), {"recipe": None}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.koek.refresh_from_db()
        self.assertFalse(self.koek.hele_batches)

    def test_admin_toont_het_veld_alleen(self) -> None:
        self.assertIn("hele_batches", admin.site._registry[Product].readonly_fields)


class GewichtBijKoppelenViaDeAPITests(ProductAPITestBase):
    """Besluit productowner 9 dec (1a, 5a vervalt): koppelen aan een recept per stuk leidt geen gewicht
    meer af. Zonder gewicht weigert het koppelen met een melding bij het veld Gewicht; het aantal
    stuks volgt daarna uit het product (deeg / (gewicht x verlies))."""

    def setUp(self) -> None:
        super().setUp()
        self.recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Bolletjesdeeg",
            batch_g=Decimal("1680"),
            default_quantity=20,
            production_loss=Decimal("12"),
            bake_loss=Decimal("0"),
            batch_invoer=False,
        )

    def _post(self, **velden: object) -> Any:
        return self.api.post(
            _url(),
            {"vat_category": self.vat_laag.pk, "name": "Bolletje", **velden},
            format="json",
        )

    def test_nieuw_product_zonder_gewicht_wordt_geweigerd_met_het_veld(self) -> None:
        response = self._post(recipe=self.recept.pk)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("gewicht", str(response.json()["weight_grams"]))
        self.assertFalse(Product.objects.filter(name="Bolletje").exists())

    def test_nieuw_product_met_gewicht_houdt_het(self) -> None:
        response = self._post(recipe=self.recept.pk, weight_grams=80)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Product.objects.get(pk=response.json()["id"]).weight_grams, 80)

    def test_bestaand_product_zonder_gewicht_koppelen_vraagt_het_gewicht(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="Bol", sku="R16I-2", vat_category=self.vat_laag
        )
        weigering = self.api.patch(_url(product.pk), {"recipe": self.recept.pk}, format="json")
        self.assertEqual(weigering.status_code, 400, weigering.content)
        self.assertIn("weight_grams", weigering.json())
        product.refresh_from_db()
        self.assertIsNone(product.recipe_id)
        goed = self.api.patch(
            _url(product.pk), {"recipe": self.recept.pk, "weight_grams": 75}, format="json"
        )
        self.assertEqual(goed.status_code, 200, goed.content)
        product.refresh_from_db()
        self.assertEqual((product.recipe_id, product.weight_grams), (self.recept.pk, 75))

    def test_bestaand_product_met_gewicht_houdt_het_bij_koppelen(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant,
            name="Bol",
            sku="R16I-1",
            vat_category=self.vat_laag,
            weight_grams=60,
        )
        response = self.api.patch(_url(product.pk), {"recipe": self.recept.pk}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        product.refresh_from_db()
        self.assertEqual(product.weight_grams, 60)

    def test_recept_per_batch_zonder_gewicht_vraagt_de_stuks_niet_het_gewicht(self) -> None:
        """Besluit productowner 9 dec ("1a", klikproef: klik9-koek werd stil 1 stuk van 1905 g): per
        batch vraagt het koppelen hoeveel stuks er uit één batch komen; het gewicht volgt."""
        self.recept.batch_invoer = True
        self.recept.save(update_fields=["batch_invoer"])
        weigering = self._post(recipe=self.recept.pk)
        self.assertEqual(weigering.status_code, 400, weigering.content)
        self.assertEqual(list(weigering.json()), ["stuks_per_batch"])
        self.assertFalse(Product.objects.filter(name="Bolletje").exists())
        goed = self._post(recipe=self.recept.pk, stuks_per_batch=20)
        self.assertEqual(goed.status_code, 201, goed.content)
        product = Product.objects.get(pk=goed.json()["id"])
        # 1.680 g deeg, 12 % verlies van het deeg (besluit productowner 10 dec, 2a), 20 stuks:
        # 1680 x 0,88 / 20 = 73,92, dus 74 g.
        self.assertEqual((product.stuks_per_batch, product.weight_grams), (20, 74))

    def test_recept_per_batch_bestaand_product_zonder_gewicht_koppelen(self) -> None:
        self.recept.batch_invoer = True
        self.recept.save(update_fields=["batch_invoer"])
        product = Product.objects.create(
            tenant=self.tenant, name="Koek", sku="R16I-5", vat_category=self.vat_laag
        )
        weigering = self.api.patch(_url(product.pk), {"recipe": self.recept.pk}, format="json")
        self.assertEqual(weigering.status_code, 400, weigering.content)
        self.assertIn("stuks_per_batch", weigering.json())
        goed = self.api.patch(
            _url(product.pk), {"recipe": self.recept.pk, "stuks_per_batch": 10}, format="json"
        )
        self.assertEqual(goed.status_code, 200, goed.content)
        product.refresh_from_db()
        # 1680 x 0,88 / 10 = 147,84, dus 148 g (verlies als % van het deeg, besluit 2a).
        self.assertEqual((product.recipe_id, product.weight_grams), (self.recept.pk, 148))

    def test_recept_per_batch_product_met_gewicht_vraagt_een_keuze_bij_koppelen(self) -> None:
        # Besluit productowner 10 dec 2026 ("1a dan is het namelijk een keuze"): geeft de batch een ander
        # gewicht per stuk dan het product, dan kiest de bakker; daarna koppelt het.
        self.recept.batch_invoer = True
        self.recept.save(update_fields=["batch_invoer"])
        eerste = self._post(recipe=self.recept.pk, weight_grams=80)
        self.assertEqual(eerste.status_code, 400, eerste.content)
        self.assertIn("gewicht_keuze", eerste.json())
        tweede = self._post(recipe=self.recept.pk, weight_grams=80, gewicht_keuze="stuk")
        self.assertEqual(tweede.status_code, 201, tweede.content)
        product = Product.objects.get(pk=tweede.json()["id"])
        self.assertEqual((product.weight_grams, product.hele_batches), (80, False))

    def test_kopie_met_recept_leidt_geen_gewicht_af(self) -> None:
        bron = Product.objects.create(
            tenant=self.tenant,
            name="Bol",
            sku="R16I-3",
            vat_category=self.vat_laag,
            recipe=self.recept,
        )
        data = self.api.post(_url(bron.pk, "duplicate"), {"copy_recipe": True}, format="json")
        self.assertEqual(data.status_code, 201, data.content)
        self.assertIsNone(Product.objects.get(pk=data.json()["id"]).weight_grams)
