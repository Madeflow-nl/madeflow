"""Een product zonder btw-categorie komt het formulier niet meer uit.

``orders.services.order_create._get_product`` weigert fail-closed te bestellen
wat geen ``vat_category`` heeft; die fout landde bij de klant in de kassa
(Winkel Hoekje, 12 recept-pdf's, 23 oktober 2026). De serializer eist het tarief
nu bij het opslaan, zodat de bakker hem ziet in plaats van de klant.
"""

from __future__ import annotations

from types import SimpleNamespace

from api.serializers.product_mgmt import ProductManagementSerializer
from core.test_base import MadeFlowTestCase
from products.models import Product, VatCategory


class BtwCategorieVerplichtTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vat_laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        self.context = {"request": SimpleNamespace(tenant=self.tenant)}

    def _serializer(self, data: dict[str, object], **kwargs: object) -> ProductManagementSerializer:
        return ProductManagementSerializer(data=data, context=self.context, **kwargs)

    def test_nieuw_product_zonder_btw_categorie_wordt_geweigerd(self) -> None:
        serializer = self._serializer({"name": "Desembrood, recept"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("vat_category", serializer.errors)

    def test_nieuw_product_met_btw_categorie_is_geldig(self) -> None:
        serializer = self._serializer({"name": "Desembrood", "vat_category": self.vat_laag.pk})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_variant_erft_tarief_van_hoofdproduct(self) -> None:
        hoofd = Product.objects.create(
            name="Desembrood", tenant=self.tenant, vat_category=self.vat_laag
        )
        serializer = self._serializer(
            {"name": "Desembrood groot", "parent": hoofd.pk, "variant_name": "Groot"}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["vat_category"], self.vat_laag)

    def test_bewerken_met_expliciet_geen_btw_wordt_geweigerd(self) -> None:
        """Het formulier stuurt het veld bij elke save mee: "geen btw" is een 400."""
        product = Product.objects.create(
            name="Desembrood", tenant=self.tenant, vat_category=self.vat_laag
        )
        serializer = ProductManagementSerializer(
            instance=product,
            data={"name": "Desembrood", "vat_category": None},
            partial=True,
            context=self.context,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("vat_category", serializer.errors)

    def test_patch_zonder_btw_veld_op_oud_product_blijft_mogelijk(self) -> None:
        """Een losse veld-PATCH (prijs, capaciteit) mag niet stuklopen op oude data.

        De 27 producten zonder tarief op prod zijn allemaal inactief; ze dichtzetten
        gebeurt bij het bewerken via het formulier, dat het veld wél meestuurt.
        """
        oud = Product.objects.create(name="Oud brood", tenant=self.tenant, vat_category=None)
        serializer = ProductManagementSerializer(
            instance=oud, data={"daily_capacity": 10}, partial=True, context=self.context
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_patch_zonder_btw_veld_blijft_geldig_als_het_product_een_tarief_heeft(self) -> None:
        product = Product.objects.create(
            name="Desembrood", tenant=self.tenant, vat_category=self.vat_laag
        )
        serializer = ProductManagementSerializer(
            instance=product, data={"name": "Desembrood groot"}, partial=True, context=self.context
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
