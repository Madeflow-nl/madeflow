"""Verkoopproduct koppelen aan een ingrediënt voor de massabalans: validatie en erven door varianten."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from products.models import Product
from products.services.massabalans_koppeling import (
    KoppelingFout,
    koppeling_fout,
    valideer_koppeling,
)
from recipes.models import Ingredient, Recipe


class MassabalansKoppelingTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.meel = Ingredient.objects.create(tenant=self.tenant, name="Testmeel", is_organic=True)

    def _product(self, naam: str = "Testmeel 20 kg", **velden: Any) -> Product:
        basis: dict[str, Any] = {
            "tenant": self.tenant,
            "name": naam,
            "sku": f"SKU-{naam}",
            "vat_category": self.vat_laag,
            "weight_grams": 20000,
            "biologisch": True,
            "is_active": True,
        }
        basis.update(velden)
        return Product.objects.create(**basis)

    def test_bio_product_zonder_recept_mag(self) -> None:
        valideer_koppeling(self._product(), self.meel)

    def test_ontkoppelen_mag_altijd(self) -> None:
        valideer_koppeling(self._product(biologisch=False), None)

    def test_ingredient_van_andere_tenant_wordt_geweigerd(self) -> None:
        ander = Tenant.objects.create(name="Andere bakkerij", slug="andere-koppeling")
        vreemd = Ingredient.objects.create(tenant=ander, name="Vreemd meel", is_organic=True)

        with self.assertRaisesMessage(KoppelingFout, "Onbekend"):
            valideer_koppeling(self._product(), vreemd)

    def test_niet_actief_ingredient_wordt_geweigerd(self) -> None:
        Ingredient.objects.filter(pk=self.meel.pk).update(is_active=False)
        self.meel.refresh_from_db()

        with self.assertRaisesMessage(KoppelingFout, "staat uit"):
            valideer_koppeling(self._product(), self.meel)

    def test_product_met_recept_wordt_geweigerd(self) -> None:
        recept = Recipe.objects.create(
            tenant=self.tenant, name="Testbrood", final_weight=Decimal("800")
        )

        with self.assertRaisesMessage(KoppelingFout, "recept"):
            valideer_koppeling(self._product(recipe=recept), self.meel)

    def test_niet_bio_product_aan_bio_ingredient_wordt_geweigerd(self) -> None:
        with self.assertRaisesMessage(KoppelingFout, "niet biologisch"):
            valideer_koppeling(self._product(biologisch=False), self.meel)

    def test_variant_van_bio_hoofdproduct_telt_als_bio_en_erft_de_koppeling(self) -> None:
        hoofd = self._product(massabalans_ingredient=self.meel)
        variant = self._product("Testmeel 5 kg", parent=hoofd, biologisch=False, weight_grams=5000)

        valideer_koppeling(variant, self.meel)
        self.assertEqual(variant.effectieve_massabalans_ingredient_id, self.meel.pk)

    def test_eigen_koppeling_van_variant_wint(self) -> None:
        ander_meel = Ingredient.objects.create(
            tenant=self.tenant, name="Ander meel", is_organic=True
        )
        hoofd = self._product(massabalans_ingredient=self.meel)
        variant = self._product("Testmeel 1 kg", parent=hoofd, massabalans_ingredient=ander_meel)

        self.assertEqual(variant.effectieve_massabalans_ingredient_id, ander_meel.pk)
        self.assertIsNone(self._product("Los").effectieve_massabalans_ingredient_id)

    def test_formulier_toetst_de_stand_na_de_wijziging(self) -> None:
        product = self._product(biologisch=False)

        self.assertIsNotNone(
            koppeling_fout({"massabalans_ingredient": self.meel}, product, self.tenant.pk)
        )
        self.assertIsNone(
            koppeling_fout(
                {"massabalans_ingredient": self.meel, "biologisch": True}, product, self.tenant.pk
            )
        )
        self.assertIsNone(koppeling_fout({"name": "Iets anders"}, product, self.tenant.pk))

    def test_productformulier_toont_het_grondstofveld(self) -> None:
        product = self._product()

        resp = self.client.get(f"/products/{product.pk}/bewerken/")

        self.assertContains(resp, "Telt in de massabalans als")
        self.assertContains(resp, 'x-show="!product.recipe"')
