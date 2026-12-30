"""Tests voor tekst-op-product feature (backoffice-kant).

Dekking:
- Service unit tests: `configure_custom_text` + `CustomTextConfigError`
  (fail-closed vangnet uit ADR-0002 Regel 2).
- API integration tests: PATCH via `ProductManagementSerializer` met
  cross-field validatie (UX-laag uit ADR-0002 Regel 2).
- Tenant isolation: tenant A kan tenant B's product niet aanpassen.

Beide lagen (Serializer en Service) testen dezelfde business rule apart,
omdat elk een andere caller beschermt. Zie ADR-0002 voor de onderbouwing.
"""

from __future__ import annotations

from decimal import Decimal

from rest_framework.test import APIClient

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import Product
from products.services.custom_text import CustomTextConfigError, configure_custom_text

BASE_URL = "/api/products/manage/"


class CustomTextServiceTests(MadeFlowTestCase):
    """Unit tests voor de custom_text service (fail-closed laag)."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(name="Chocoladetaart", tenant=self.tenant)

    def test_enable_with_fee(self) -> None:
        """allows=True + fee=2.50 is een geldige configuratie."""
        configure_custom_text(self.product, allows=True, fee=Decimal("2.50"))
        self.product.refresh_from_db()
        self.assertTrue(self.product.allows_custom_text)
        self.assertEqual(self.product.custom_text_fee, Decimal("2.50"))

    def test_enable_without_fee(self) -> None:
        """allows=True + fee=None betekent gratis tekst-optie."""
        configure_custom_text(self.product, allows=True, fee=None)
        self.product.refresh_from_db()
        self.assertTrue(self.product.allows_custom_text)
        self.assertIsNone(self.product.custom_text_fee)

    def test_disable_without_fee(self) -> None:
        """allows=False + fee=None is default, feature uit."""
        # Zet eerst aan, dan weer uit
        configure_custom_text(self.product, allows=True, fee=Decimal("2.50"))
        configure_custom_text(self.product, allows=False, fee=None)
        self.product.refresh_from_db()
        self.assertFalse(self.product.allows_custom_text)
        self.assertIsNone(self.product.custom_text_fee)

    def test_fee_without_allows_raises(self) -> None:
        """allows=False + fee=2.50 is inconsistent, service raised."""
        with self.assertRaises(CustomTextConfigError) as ctx:
            configure_custom_text(self.product, allows=False, fee=Decimal("2.50"))
        self.assertIn("custom_text_fee", str(ctx.exception))

        # Product is niet gewijzigd
        self.product.refresh_from_db()
        self.assertFalse(self.product.allows_custom_text)
        self.assertIsNone(self.product.custom_text_fee)

    def test_zero_fee_is_valid(self) -> None:
        """Fee=0.00 is een geldige waarde (expliciet gratis)."""
        configure_custom_text(self.product, allows=True, fee=Decimal("0.00"))
        self.product.refresh_from_db()
        self.assertTrue(self.product.allows_custom_text)
        self.assertEqual(self.product.custom_text_fee, Decimal("0.00"))


class CustomTextAPITests(MadeFlowTestCase):
    """Integration tests via DRF ProductManagementSerializer PATCH."""

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)
        self.product = Product.objects.create(name="Chocoladetaart", tenant=self.tenant)

    def _patch(self, data: dict[str, object]) -> object:
        return self.api.patch(
            f"{BASE_URL}{self.product.pk}/",
            data,
            format="json",
        )

    def test_default_state(self) -> None:
        """Nieuw product heeft allows_custom_text=False en custom_text_fee=None."""
        self.assertFalse(self.product.allows_custom_text)
        self.assertIsNone(self.product.custom_text_fee)

    def test_enable_with_fee(self) -> None:
        """Happy path: PATCH allows=True + fee=2.50 werkt."""
        resp = self._patch({"allows_custom_text": True, "custom_text_fee": "2.50"})
        self.assertEqual(resp.status_code, 200)  # type: ignore[attr-defined]
        self.product.refresh_from_db()
        self.assertTrue(self.product.allows_custom_text)
        self.assertEqual(self.product.custom_text_fee, Decimal("2.50"))

    def test_enable_without_fee(self) -> None:
        """Happy path: PATCH allows=True + fee=None (gratis tekst)."""
        resp = self._patch({"allows_custom_text": True, "custom_text_fee": None})
        self.assertEqual(resp.status_code, 200)  # type: ignore[attr-defined]
        self.product.refresh_from_db()
        self.assertTrue(self.product.allows_custom_text)
        self.assertIsNone(self.product.custom_text_fee)

    def test_fee_without_allows_rejected(self) -> None:
        """Cross-field: allows=False + fee=2.50 → 400 met veldnaam."""
        resp = self._patch({"allows_custom_text": False, "custom_text_fee": "2.50"})
        self.assertEqual(resp.status_code, 400)  # type: ignore[attr-defined]
        self.assertIn("custom_text_fee", resp.json())  # type: ignore[attr-defined]

        self.product.refresh_from_db()
        self.assertFalse(self.product.allows_custom_text)
        self.assertIsNone(self.product.custom_text_fee)

    def test_partial_disable_without_fee_clear_rejected(self) -> None:
        """Effective state check: existing (True, 2.50), PATCH allows=False → 400.

        De cross-field validatie kijkt naar de effective state (attrs + instance),
        niet alleen naar wat in de PATCH payload zit. Dus een partial disable
        zonder ook de fee te clearen blijft inconsistent en wordt geweigerd.
        """
        # Opstelling: feature al aan met fee
        self.product.allows_custom_text = True
        self.product.custom_text_fee = Decimal("2.50")
        self.product.save(update_fields=["allows_custom_text", "custom_text_fee"])

        # Disable zonder fee mee te sturen
        resp = self._patch({"allows_custom_text": False})
        self.assertEqual(resp.status_code, 400)  # type: ignore[attr-defined]

        # Niks veranderd in de DB
        self.product.refresh_from_db()
        self.assertTrue(self.product.allows_custom_text)
        self.assertEqual(self.product.custom_text_fee, Decimal("2.50"))

    def test_disable_with_explicit_fee_clear(self) -> None:
        """Existing (True, 2.50), PATCH allows=False + fee=null → 200."""
        self.product.allows_custom_text = True
        self.product.custom_text_fee = Decimal("2.50")
        self.product.save(update_fields=["allows_custom_text", "custom_text_fee"])

        resp = self._patch({"allows_custom_text": False, "custom_text_fee": None})
        self.assertEqual(resp.status_code, 200)  # type: ignore[attr-defined]

        self.product.refresh_from_db()
        self.assertFalse(self.product.allows_custom_text)
        self.assertIsNone(self.product.custom_text_fee)

    def test_get_exposes_fields(self) -> None:
        """GET product retourneert de twee nieuwe velden."""
        self.product.allows_custom_text = True
        self.product.custom_text_fee = Decimal("1.25")
        self.product.save(update_fields=["allows_custom_text", "custom_text_fee"])

        resp = self.api.get(f"{BASE_URL}{self.product.pk}/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("allows_custom_text", data)
        self.assertIn("custom_text_fee", data)
        self.assertTrue(data["allows_custom_text"])
        self.assertEqual(data["custom_text_fee"], "1.25")


class CustomTextTenantIsolationTests(TwoTenantTestCase):
    """Tenant A mag tenant B's product-custom_text niet aanpassen."""

    def setUp(self) -> None:
        super().setUp()
        # Product op tenant B
        self.other_product = Product.objects.create(
            name="Andermans Taart",
            tenant=self.other_tenant,
        )

    def test_other_tenant_cannot_patch(self) -> None:
        """API call als tenant A (own_user, own domain) naar tenant B's product → 404."""
        api = APIClient()
        api.force_authenticate(user=self.user)  # tenant A user

        resp = api.patch(
            f"{BASE_URL}{self.other_product.pk}/",
            {"allows_custom_text": True, "custom_text_fee": "2.50"},
            format="json",
            HTTP_HOST=self.TENANT_DOMAIN,  # tenant A domain
        )

        # Product is niet zichtbaar voor tenant A dus 404
        self.assertEqual(resp.status_code, 404)

        # Product op tenant B is niet gewijzigd
        self.other_product.refresh_from_db()
        self.assertFalse(self.other_product.allows_custom_text)
        self.assertIsNone(self.other_product.custom_text_fee)
