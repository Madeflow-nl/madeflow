"""Tests voor Tenant.default_custom_text_max_chars.

COMMIT_2 van PLAN_TEKST_OP_PRODUCT: dekt validators (1-500), default-waarde
(30), en model-instantiatie. Geen view- of API-tests; die komen in COMMIT_3
(TenantSettingsWebshopSerializer).
"""

from __future__ import annotations

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase


class TenantDefaultCustomTextMaxCharsTests(MadeFlowTestCase):
    """Unit tests voor het nieuwe Tenant-veld."""

    def test_default_value_is_30(self) -> None:
        """Nieuwe Tenant heeft default_custom_text_max_chars=30 zonder opgave."""
        self.assertEqual(self.tenant.default_custom_text_max_chars, 30)

    def test_accepts_valid_value(self) -> None:
        """Tussenliggende waarde (50) is geldig en wordt persistent."""
        self.tenant.default_custom_text_max_chars = 50
        self.tenant.full_clean()
        self.tenant.save()
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.default_custom_text_max_chars, 50)

    def test_accepts_min_boundary(self) -> None:
        """1 is de ondergrens en wordt geaccepteerd."""
        self.tenant.default_custom_text_max_chars = 1
        self.tenant.full_clean()  # Geen ValidationError

    def test_accepts_max_boundary(self) -> None:
        """500 is de bovengrens en wordt geaccepteerd."""
        self.tenant.default_custom_text_max_chars = 500
        self.tenant.full_clean()

    def test_rejects_zero(self) -> None:
        """0 valt onder MinValueValidator(1) en faalt."""
        self.tenant.default_custom_text_max_chars = 0
        with self.assertRaises(ValidationError):
            self.tenant.full_clean()

    def test_rejects_above_max(self) -> None:
        """501 valt boven MaxValueValidator(500) en faalt."""
        self.tenant.default_custom_text_max_chars = 501
        with self.assertRaises(ValidationError):
            self.tenant.full_clean()
