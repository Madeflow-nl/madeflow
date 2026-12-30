"""Tests voor KassaSettings + auto-create signal.

PLAN_KASSA_PINCODE_LOGIN COMMIT_1. Patroon: payments/tests_payment_settings.py.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from kassa.models import KassaSettings


class KassaSettingsAutoCreateTests(MadeFlowTestCase):
    """Post-save signal maakt KassaSettings aan bij elke nieuwe Tenant."""

    def test_kassa_settings_auto_created_on_tenant_create(self) -> None:
        new_tenant = Tenant.objects.create(name="Nieuwe Bakker", slug="nieuwe-bakker")
        self.assertTrue(
            KassaSettings.objects.filter(tenant=new_tenant).exists(),
            "Signal moet KassaSettings aanmaken bij nieuwe Tenant",
        )

    def test_kassa_settings_defaults(self) -> None:
        """Default: auto-vergrendelen uit (null) en niet vergrendelen na verkoop."""
        new_tenant = Tenant.objects.create(name="Default Bakker", slug="default-bakker")
        settings = KassaSettings.objects.get(tenant=new_tenant)
        self.assertIsNone(settings.auto_lock_after_minutes)
        self.assertFalse(settings.lock_after_each_sale)


class KassaSettingsConstraintTests(MadeFlowTestCase):
    """OneToOne-uniek per tenant + validatie op de instelvelden."""

    def test_one_to_one_unique_per_tenant(self) -> None:
        """Een tweede KassaSettings voor dezelfde tenant faalt (OneToOne)."""
        # self.tenant heeft al settings via het signal (Tenant.load()) of get_or_create.
        KassaSettings.objects.get_or_create(tenant=self.tenant)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                KassaSettings.objects.create(tenant=self.tenant)

    def test_negative_auto_lock_minutes_rejected(self) -> None:
        """Negatieve auto-lock-tijd wordt geweigerd (PositiveSmallIntegerField)."""
        settings = KassaSettings.objects.get_or_create(tenant=self.tenant)[0]
        settings.auto_lock_after_minutes = -5
        with self.assertRaises(ValidationError):
            settings.full_clean()
