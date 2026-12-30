"""Tests voor ``ProductDupliceerSerializer`` (de opties van de dupliceer-modal)."""

from __future__ import annotations

from django.test import SimpleTestCase

from api.serializers.product_dupliceer import ProductDupliceerSerializer


class ProductDupliceerSerializerTests(SimpleTestCase):
    def test_standaard_neemt_prijzen_en_categorieen_mee_maar_is_een_concept(self) -> None:
        s = ProductDupliceerSerializer(data={})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(
            s.validated_data,
            {
                "copy_prices": True,
                "copy_categories": True,
                "copy_recipe": False,
                "zichtbaar": False,
            },
        )

    def test_alle_opties_worden_overgenomen(self) -> None:
        s = ProductDupliceerSerializer(
            data={
                "name": "Kopie",
                "copy_prices": False,
                "copy_categories": False,
                "copy_recipe": True,
                "zichtbaar": True,
            }
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(
            (
                s.validated_data["name"],
                s.validated_data["zichtbaar"],
                s.validated_data["copy_recipe"],
            ),
            ("Kopie", True, True),
        )

    def test_rommel_is_ongeldig(self) -> None:
        self.assertFalse(ProductDupliceerSerializer(data={"zichtbaar": "misschien"}).is_valid())
        self.assertFalse(ProductDupliceerSerializer(data={"name": "x" * 201}).is_valid())
