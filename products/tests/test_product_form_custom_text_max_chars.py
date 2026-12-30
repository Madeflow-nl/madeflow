"""Tests voor ProductManagementSerializer.custom_text_max_chars veld.

COMMIT_3 van PLAN_TEKST_OP_PRODUCT: dekt het nieuwe veld in de DRF Serializer
en de single-field validatie via `validate_custom_text_max_chars()`. Cross-field
gedrag tussen allows_custom_text/custom_text_fee blijft ongewijzigd (dry-run 3).
"""

from __future__ import annotations

from rest_framework.test import APIClient

from core.test_base import MadeFlowTestCase
from products.models import Product

BASE_URL = "/api/products/manage/"


class ProductMaxCharsSerializerTests(MadeFlowTestCase):
    """PATCH-flow via ProductManagementSerializer."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(name="Chocoladetaart", tenant=self.tenant)
        self.api_client = APIClient()
        self.api_client.force_authenticate(user=self.user)

    def test_default_none_in_get(self) -> None:
        """Nieuw product heeft custom_text_max_chars=None in de API-response."""
        response = self.api_client.get(f"{BASE_URL}{self.product.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data["custom_text_max_chars"])

    def test_patch_valid_override(self) -> None:
        """PATCH met geldig getal (75) wordt opgeslagen."""
        response = self.api_client.patch(
            f"{BASE_URL}{self.product.pk}/",
            {"custom_text_max_chars": 75},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.product.refresh_from_db()
        self.assertEqual(self.product.custom_text_max_chars, 75)

    def test_patch_null_clears_override(self) -> None:
        """PATCH met null haalt de override weg (terug naar tenant-default)."""
        self.product.custom_text_max_chars = 75
        self.product.save()
        response = self.api_client.patch(
            f"{BASE_URL}{self.product.pk}/",
            {"custom_text_max_chars": None},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.product.refresh_from_db()
        self.assertIsNone(self.product.custom_text_max_chars)

    def test_patch_zero_rejected(self) -> None:
        """0 valt buiten 1-500 grens en wordt afgewezen met veldnaam."""
        response = self.api_client.patch(
            f"{BASE_URL}{self.product.pk}/",
            {"custom_text_max_chars": 0},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("custom_text_max_chars", response.data)

    def test_patch_above_max_rejected(self) -> None:
        """501 valt buiten 1-500 grens en wordt afgewezen."""
        response = self.api_client.patch(
            f"{BASE_URL}{self.product.pk}/",
            {"custom_text_max_chars": 501},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("custom_text_max_chars", response.data)
