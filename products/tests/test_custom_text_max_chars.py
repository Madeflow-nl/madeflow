"""Tests voor Product.custom_text_max_chars + effective_custom_text_max_chars().

COMMIT_2 van PLAN_TEKST_OP_PRODUCT: dekt de twee-laags max_chars-fallback
(tenant-default + per-product override) en de helper-method. Inclusief
`assertNumQueries(0)` om te bewijzen dat de helper geen extra query
triggert wanneer product is geladen met select_related('tenant').
"""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from products.models import Product


class ProductCustomTextMaxCharsTests(MadeFlowTestCase):
    """Unit tests voor max_chars veld + effectieve fallback."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(name="Chocoladetaart", tenant=self.tenant)

    def test_default_is_none(self) -> None:
        """Nieuw product heeft custom_text_max_chars=None (gebruikt tenant-default)."""
        self.assertIsNone(self.product.custom_text_max_chars)

    def test_effective_falls_back_to_tenant_default(self) -> None:
        """Met None op product valt effective_custom_text_max_chars terug op tenant."""
        self.tenant.default_custom_text_max_chars = 30
        self.tenant.save()
        self.product.custom_text_max_chars = None
        self.assertEqual(self.product.effective_custom_text_max_chars(), 30)

    def test_effective_uses_product_override(self) -> None:
        """Override op product wint van tenant-default."""
        self.tenant.default_custom_text_max_chars = 30
        self.tenant.save()
        self.product.custom_text_max_chars = 75
        self.product.save()
        self.product.refresh_from_db()
        self.assertEqual(self.product.effective_custom_text_max_chars(), 75)

    def test_effective_helper_no_extra_query(self) -> None:
        """Helper moet 0 queries doen als product met select_related('tenant') is geladen."""
        product = Product.objects.select_related("tenant").get(pk=self.product.pk)
        with self.assertNumQueries(0):
            result = product.effective_custom_text_max_chars()
        # Sanity: en de waarde klopt ook (default-tenant 30).
        self.assertEqual(result, 30)

    def test_accepts_override_value(self) -> None:
        """Override-waarde 200 is geldig en wordt opgeslagen."""
        self.product.custom_text_max_chars = 200
        self.product.full_clean()
        self.product.save()
        self.product.refresh_from_db()
        self.assertEqual(self.product.custom_text_max_chars, 200)
