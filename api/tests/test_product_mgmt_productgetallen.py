"""Productgewicht en stuks per batch via één service (COMMIT_R11d, V-batch).

Productscherm (ook een variant), productkopie en catalogusimport zetten ``weight_grams`` en
``stuks_per_batch`` via ``recipes.services.productgewicht.zet_productgetallen``.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from api.tests._base import ProductAPITestBase, _url
from core.models import Tenant
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services import productgewicht

_SERVICE = "recipes.services.productgewicht.zet_productgetallen"


class ProductgetallenViaDeServiceTests(ProductAPITestBase):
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
        self.regel = RecipeIngredient.objects.create(
            recipe=self.recept, ingredient=bloem, amount_grams=Decimal("6000"), percentage=100
        )
        self.koek = Product.objects.create(
            tenant=self.tenant,
            name="Boterkoek rond",
            sku="R11D-1",
            vat_category=self.vat_laag,
            recipe=self.recept,
            weight_grams=143,
        )

    def _recept_stand(self) -> tuple[object, ...]:
        self.recept.refresh_from_db()
        self.regel.refresh_from_db()
        return (
            self.recept.final_weight,
            self.recept.batch_g,
            self.recept.default_quantity,
            self.regel.amount_grams,
            self.regel.percentage,
        )

    def test_stuks_per_batch_wijzigen_zonder_passend_gewicht_vraagt_een_keuze(self) -> None:
        voor = self._recept_stand()
        response = self.api.patch(
            _url(self.koek.pk), {"stuks_per_batch": 4, "weight_grams": 143}, format="json"
        )
        # 42 x 142,86 g = 6000,12 g per batch, in 4 stuks: de batch geeft 1500 g per stuk, het
        # product heeft 143 g. Niets stil (besluit productowner 10 dec 2026): de bakker kiest.
        self.assertEqual(response.status_code, 400, response.content)
        keuze = response.json()["gewicht_keuze"]
        self.assertEqual(
            {k: int(v) for k, v in keuze.items() if v is not None},
            {"gewicht": 143, "batch_gewicht": 1500, "stuks_voorstel": 41},
        )
        self.koek.refresh_from_db()
        self.assertIsNone(self.koek.stuks_per_batch)
        self.assertEqual(self._recept_stand(), voor)

    def test_keuze_stuk_houdt_het_gewicht_en_rekent_per_stuk(self) -> None:
        response = self.api.patch(
            _url(self.koek.pk),
            {"stuks_per_batch": 4, "weight_grams": 143, "gewicht_keuze": "stuk"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.koek.refresh_from_db()
        # Het getypte aantal blijft staan (klikproef 10 dec 2026); de productie rekent per stuk.
        self.assertEqual(
            (self.koek.weight_grams, self.koek.stuks_per_batch, self.koek.hele_batches),
            (143, 4, False),
        )
        # Opnieuw opslaan zonder wijziging vraagt niets: het product rekent per stuk.
        response = self.api.patch(_url(self.koek.pk), {"weight_grams": 150}, format="json")
        self.assertEqual(response.status_code, 200, response.content)

    def test_keuze_batch_is_het_gewicht_van_de_batch_sturen(self) -> None:
        response = self.api.patch(
            _url(self.koek.pk), {"stuks_per_batch": 4, "weight_grams": 1500}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.koek.refresh_from_db()
        self.assertEqual((self.koek.stuks_per_batch, self.koek.weight_grams), (4, 1500))

    def test_een_ongewijzigd_product_dat_al_afwijkt_blokkeert_niet(self) -> None:
        Product.objects.filter(pk=self.koek.pk).update(stuks_per_batch=4, hele_batches=True)
        response = self.api.patch(_url(self.koek.pk), {"name": "Boterkoek nieuw"}, format="json")
        self.assertEqual(response.status_code, 200, response.content)

    def test_vergelijkbaar_gewicht_bij_koppelen_vraagt_geen_keuze(self) -> None:
        # 6000,12 g in 42 stuks = 143 g: gelijk aan het product.
        response = self.api.patch(_url(self.koek.pk), {"weight_grams": 143}, format="json")
        self.assertEqual(response.status_code, 200, response.content)

    def test_gewicht_van_een_product_per_stuk_laat_het_recept_staan(self) -> None:
        Recipe.objects.filter(pk=self.recept.pk).update(batch_invoer=False)
        voor = self._recept_stand()
        response = self.api.patch(_url(self.koek.pk), {"weight_grams": 180}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.koek.refresh_from_db()
        self.assertEqual(self.koek.weight_grams, 180)
        self.assertEqual(self._recept_stand(), voor)

    def test_variant_gaat_via_de_service(self) -> None:
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Boterkoek",
            variant_name="Klein",
            sku="R11D-2",
            parent=self.koek,
            vat_category=self.vat_laag,
            weight_grams=100,
        )
        with patch(_SERVICE, wraps=productgewicht.zet_productgetallen) as service:
            response = self.api.patch(_url(variant.pk), {"stuks_per_batch": 84}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        service.assert_called_once()
        variant.refresh_from_db()
        # Een variant leent het recept van zijn ouder: 6000,12 g in 84 stuks = 71 g per stuk; het
        # ingevulde gewicht (100 g) blijft staan, de bakker kiest.
        self.assertEqual((variant.stuks_per_batch, variant.weight_grams), (84, 100))

    def test_volgt_de_receptversie_weigert_buiten_een_proef_zoals_nu(self) -> None:
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        with patch(_SERVICE) as service:
            response = self.api.patch(_url(self.koek.pk), {"stuks_per_batch": 4}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        service.assert_not_called()
        self.koek.refresh_from_db()
        self.assertEqual((self.koek.stuks_per_batch, self.koek.weight_grams), (None, 143))

    def test_nul_of_negatief_geweigerd_en_niets_bewaard(self) -> None:
        for stuks in (0, -3):
            response = self.api.patch(_url(self.koek.pk), {"stuks_per_batch": stuks}, format="json")
            self.assertEqual(response.status_code, 400, response.content)
        self.koek.refresh_from_db()
        self.assertEqual((self.koek.stuks_per_batch, self.koek.weight_grams), (None, 143))

    def test_product_van_een_andere_bakkerij_geeft_404(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander-r11d")
        vreemd = Product.objects.create(tenant=ander, name="Vreemd", sku="R11D-X")
        response = self.api.patch(_url(vreemd.pk), {"stuks_per_batch": 4}, format="json")
        self.assertEqual(response.status_code, 404)
        vreemd.refresh_from_db()
        self.assertIsNone(vreemd.stuks_per_batch)

    def test_nieuw_product_gaat_via_de_service(self) -> None:
        with patch(_SERVICE, wraps=productgewicht.zet_productgetallen) as service:
            response = self.api.post(
                _url(),
                {
                    "name": "Boterkoek groot",
                    "sku": "R11D-3",
                    "vat_category": self.vat_laag.pk,
                    "recipe": self.recept.pk,
                    "stuks_per_batch": 2,
                },
                format="json",
            )
        self.assertEqual(response.status_code, 201, response.content)
        service.assert_called_once()
        nieuw = Product.objects.get(sku="R11D-3")
        self.assertEqual((nieuw.stuks_per_batch, nieuw.weight_grams), (2, 3000))

    def test_productkopie_zet_het_gewicht_via_de_service(self) -> None:
        with patch(
            "api.views.product_mgmt.zet_productgetallen", wraps=productgewicht.zet_productgetallen
        ) as service:
            data = self.api.post(_url(self.koek.pk, "duplicate"), {}, format="json").json()
        service.assert_called_once()
        kopie = Product.objects.get(pk=data["id"])
        self.assertEqual(kopie.weight_grams, 143)
        self.assertIsNone(kopie.stuks_per_batch)
