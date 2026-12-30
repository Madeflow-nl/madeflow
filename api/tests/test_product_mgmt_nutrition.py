"""Auto-gemergde from api/tests_product_nutrition.py (3.2.4b)."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from products.models import Product


class NutritionSyncViaManagementSerializerTests(MadeFlowTestCase):
    """Test that nutrition fields can be written via ProductManagementSerializer."""

    def test_nutrition_fields_saved_on_product(self) -> None:
        """Sync: nutrition fields are written to Product via management serializer."""
        from api.serializers import ProductManagementSerializer

        product = Product.objects.create(tenant=self.tenant, name="Sync Nutrition Product")
        nutrition_data = {
            "name": product.name,
            "energy_kj": "1418",
            "fat": "1.0",
            "saturated_fat": "0.15",
            "carbohydrates": "72.5",
            "sugars": "0.6",
            "protein": "10.5",
            "salt": "0.01",
        }
        request = type("FakeRequest", (), {"tenant": self.tenant})()
        serializer = ProductManagementSerializer(
            product, data=nutrition_data, partial=True, context={"request": request}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer.save()

        product.refresh_from_db()
        self.assertEqual(product.energy_kj, Decimal("1418"))
        self.assertEqual(product.fat, Decimal("1.0"))
        self.assertEqual(product.saturated_fat, Decimal("0.15"))
        self.assertEqual(product.carbohydrates, Decimal("72.5"))
        self.assertEqual(product.sugars, Decimal("0.6"))
        self.assertEqual(product.protein, Decimal("10.5"))
        self.assertEqual(product.salt, Decimal("0.01"))
