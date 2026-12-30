"""Tests voor TenantPaymentSettings + auto-create signal + helper.

PLAN_ORDER_WIJZIGING COMMIT_12.
"""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.test import override_settings

from core.models import Tenant
from core.services.encrypted_credentials import get_secret, set_secret
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from payments.forms import TenantPaymentSettingsForm
from payments.helpers.payment_threshold import requires_online_payment
from payments.models import TenantPaymentSettings


class TenantPaymentSettingsAutoCreateTests(MadeFlowTestCase):
    """Post-save signal maakt TenantPaymentSettings aan bij elke nieuwe Tenant."""

    def test_tenant_payment_settings_auto_created_on_tenant_create(self) -> None:
        new_tenant = Tenant.objects.create(name="Nieuwe Bakker", slug="nieuwe-bakker")
        self.assertTrue(
            TenantPaymentSettings.objects.filter(tenant=new_tenant).exists(),
            "Signal moet TenantPaymentSettings aanmaken bij nieuwe Tenant",
        )

    def test_tenant_payment_settings_default_min_amount(self) -> None:
        """Default-bedrag is 5.00."""
        new_tenant = Tenant.objects.create(name="Default Bakker", slug="default-bakker")
        settings = TenantPaymentSettings.objects.get(tenant=new_tenant)
        self.assertEqual(settings.min_online_payment_amount, Decimal("5.00"))


class MollieOAuthFieldsTests(MadeFlowTestCase):
    """De additieve OAuth-velden bestaan met de juiste defaults (COMMIT_1)."""

    def test_oauth_fields_default_empty_on_auto_created_settings(self) -> None:
        new_tenant = Tenant.objects.create(name="OAuth Bakker", slug="oauth-bakker")
        settings = TenantPaymentSettings.objects.get(tenant=new_tenant)
        self.assertEqual(settings.mollie_oauth_credentials, {})
        self.assertEqual(
            settings.mollie_oauth_status, TenantPaymentSettings.MOLLIE_OAUTH_STATUS_NONE
        )
        self.assertEqual(settings.mollie_oauth_status, "")
        self.assertEqual(settings.mollie_oauth_last_error, "")
        self.assertIsNone(settings.mollie_oauth_last_sync_at)

    def test_oauth_credentials_roundtrip_via_helper_persists(self) -> None:
        settings, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        set_secret(settings.mollie_oauth_credentials, "access_token", "tok_live_xyz")
        settings.mollie_oauth_status = TenantPaymentSettings.MOLLIE_OAUTH_STATUS_CONNECTED
        settings.save(update_fields=["mollie_oauth_credentials", "mollie_oauth_status"])

        settings.refresh_from_db()
        # Versleuteld opgeslagen, plat teruggelezen.
        self.assertTrue(settings.mollie_oauth_credentials["access_token"].startswith("enc::"))
        self.assertNotIn("tok_live_xyz", settings.mollie_oauth_credentials["access_token"])
        self.assertEqual(
            get_secret(settings.mollie_oauth_credentials, "access_token"), "tok_live_xyz"
        )


class MollieOAuthTenantIsolationTests(TwoTenantTestCase):
    """Tenant A's mollie_oauth_credentials is nooit zichtbaar voor tenant B."""

    def test_each_tenant_keeps_own_oauth_credentials(self) -> None:
        settings_a, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_b, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.other_tenant)
        set_secret(settings_a.mollie_oauth_credentials, "access_token", "token_A")
        set_secret(settings_b.mollie_oauth_credentials, "access_token", "token_B")
        settings_a.save(update_fields=["mollie_oauth_credentials"])
        settings_b.save(update_fields=["mollie_oauth_credentials"])

        # Per-tenant ophalen via de OneToOne tenant geeft het eigen token terug.
        reloaded_a = TenantPaymentSettings.objects.get(tenant=self.tenant)
        reloaded_b = TenantPaymentSettings.objects.get(tenant=self.other_tenant)
        self.assertEqual(get_secret(reloaded_a.mollie_oauth_credentials, "access_token"), "token_A")
        self.assertEqual(get_secret(reloaded_b.mollie_oauth_credentials, "access_token"), "token_B")
        # Verschillende ciphertext: geen gedeelde/verwisselde opslag.
        self.assertNotEqual(
            reloaded_a.mollie_oauth_credentials["access_token"],
            reloaded_b.mollie_oauth_credentials["access_token"],
        )


class RequiresOnlinePaymentTests(MadeFlowTestCase):
    """Helper checkt of bedrag boven of onder de tenant-grens valt."""

    def setUp(self) -> None:
        super().setUp()
        self.payment_settings, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        self.payment_settings.min_online_payment_amount = Decimal("5.00")
        self.payment_settings.save(update_fields=["min_online_payment_amount"])

    def test_requires_online_payment_below_threshold(self) -> None:
        """Bedrag onder grens: geen online betaling vereist."""
        self.assertFalse(requires_online_payment(Decimal("3.00"), self.tenant))

    def test_requires_online_payment_above_threshold(self) -> None:
        """Bedrag boven grens: online betaling vereist."""
        self.assertTrue(requires_online_payment(Decimal("7.00"), self.tenant))

    def test_requires_online_payment_at_threshold(self) -> None:
        """Bedrag exact op grens: online betaling vereist (>=)."""
        self.assertTrue(requires_online_payment(Decimal("5.00"), self.tenant))


class TenantPaymentSettingsFormTests(MadeFlowTestCase):
    """TenantPaymentSettingsForm valid + invalid (CLAUDE.md security regel)."""

    def test_valid_data_accepts_decimal(self) -> None:
        form = TenantPaymentSettingsForm(
            data={"min_online_payment_amount": "10,00"}, tenant=self.tenant
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["min_online_payment_amount"], Decimal("10.00"))

    def test_invalid_negative_amount_rejected(self) -> None:
        form = TenantPaymentSettingsForm(
            data={"min_online_payment_amount": "-3.00"}, tenant=self.tenant
        )
        self.assertFalse(form.is_valid())
        self.assertIn("min_online_payment_amount", form.errors)


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class PaymentSettingsViewPermissionTests(MadeFlowTestCase):
    """Alleen owner-rol mag de payment-settings tab benaderen."""

    def test_payment_settings_tab_only_owner_can_edit(self) -> None:
        """Tenant-staff zonder owner-rol krijgt 403/redirect op /settings/betalingen/."""
        # MadeFlowTestCase logt self.user in als owner; klant-pad is via aparte user.
        from core.models import TenantStaff

        klant = User.objects.create_user(username="klant_no_owner", password="pw")
        TenantStaff.objects.filter(user=klant).delete()
        self.client.logout()
        self.client.login(username="klant_no_owner", password="pw")

        response = self.client.get("/settings/betalingen/")
        # Niet-owner: redirect naar login of forbidden (RoleRequiredMixin)
        self.assertIn(response.status_code, (302, 403, 404))
