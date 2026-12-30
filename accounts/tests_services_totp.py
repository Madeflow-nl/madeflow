"""Tests voor accounts/services/totp.py (TOTP-2FA service-laag, fail-closed).

Conform CLAUDE.md: business-logica in de service-laag krijgt een test in dezelfde
commit. Geldige code via ``django_otp.oath.totp`` (±1-stap verify-tolerantie →
geen window-flake).
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import TotpRecoveryCode
from accounts.services.totp import (
    build_provisioning_uri,
    confirm_enrollment,
    format_secret_key,
    get_or_create_enrollment_device,
    has_confirmed_device,
    has_other_tenant_membership,
    reset_totp,
    verify_login_code,
)
from core.models import ActivityLog, TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase


def _valid_token(device: TOTPDevice) -> str:
    """De actuele geldige TOTP-code voor ``device`` (zelfde window als verify)."""
    from django_otp.oath import totp

    value = totp(device.bin_key, step=device.step, t0=device.t0, digits=device.digits)
    return str(value).zfill(device.digits)


class TotpServiceTests(MadeFlowTestCase):
    """Fail-closed token-match in de service-laag."""

    def test_get_or_create_is_idempotent(self) -> None:
        first = get_or_create_enrollment_device(self.user)
        second = get_or_create_enrollment_device(self.user)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(TOTPDevice.objects.filter(user=self.user).count(), 1)

    def test_get_or_create_never_returns_confirmed_device(self) -> None:
        """2FA-bypass dicht: een bevestigd device wordt nooit als inschrijf-device hergebruikt."""
        confirmed = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        device = get_or_create_enrollment_device(self.user)
        self.assertNotEqual(device.pk, confirmed.pk)
        self.assertFalse(device.confirmed)

    def test_has_confirmed_device(self) -> None:
        self.assertFalse(has_confirmed_device(self.user))
        TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        self.assertTrue(has_confirmed_device(self.user))

    def test_provisioning_uri_bevat_bakkerijnaam_als_issuer(self) -> None:
        device = get_or_create_enrollment_device(self.user)
        uri = build_provisioning_uri(device, "Test Bakker", "jan")
        self.assertTrue(uri.startswith("otpauth://totp/Test%20Bakker:jan?"))
        self.assertIn("issuer=Test%20Bakker", uri)
        self.assertIn("secret=", uri)

    def test_format_secret_key_groepjes_van_vier(self) -> None:
        device = get_or_create_enrollment_device(self.user)
        key = format_secret_key(device)
        groups = key.split(" ")
        self.assertTrue(all(len(g) <= 4 for g in groups))
        # Zelfde secret als in de provisioning-URI, alleen leesbaar gegroepeerd.
        self.assertIn(key.replace(" ", ""), build_provisioning_uri(device, "x", "y"))

    def test_reset_totp_wist_device_codes_en_logt(self) -> None:
        TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        TotpRecoveryCode.objects.create(user=self.user, code_hash="x")
        reset_totp(staff=self.staff, tenant=self.tenant, actor=self.user)
        self.assertEqual(TOTPDevice.objects.filter(user=self.user).count(), 0)
        self.assertEqual(TotpRecoveryCode.objects.filter(user=self.user).count(), 0)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="totp_reset_door_eigenaar"
            ).exists()
        )

    def test_confirm_enrollment_valid_code(self) -> None:
        device = get_or_create_enrollment_device(self.user)
        confirmed = confirm_enrollment(self.user, _valid_token(device))
        self.assertIsNotNone(confirmed)
        device.refresh_from_db()
        self.assertTrue(device.confirmed)

    def test_confirm_enrollment_wrong_code_fails_closed(self) -> None:
        get_or_create_enrollment_device(self.user)
        self.assertIsNone(confirm_enrollment(self.user, "000000"))

    def test_verify_login_no_device_fails_closed(self) -> None:
        self.assertIsNone(verify_login_code(self.user, "123456"))

    def test_verify_login_valid_code(self) -> None:
        device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        self.assertIsNotNone(verify_login_code(self.user, _valid_token(device)))


class TotpResetIsolationTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        self.recovery = TotpRecoveryCode.objects.create(user=self.user, code_hash="x")

    def assert_security_state_untouched(self) -> None:
        self.assertTrue(TOTPDevice.objects.filter(pk=self.device.pk).exists())
        self.assertTrue(TotpRecoveryCode.objects.filter(pk=self.recovery.pk).exists())
        self.assertFalse(
            ActivityLog.objects.filter(
                tenant=self.tenant,
                action="totp_reset_door_eigenaar",
            ).exists()
        )

    def test_other_tenant_membership_telt_actief_en_inactief(self) -> None:
        self.assertFalse(has_other_tenant_membership(self.staff))
        other_membership = TenantStaff.objects.create(
            user=self.user,
            tenant=self.other_tenant,
            role=TenantStaff.ROLE_BAKER,
        )
        self.assertTrue(has_other_tenant_membership(self.staff))

        other_membership.is_active = False
        other_membership.save(update_fields=["is_active"])

        self.assertTrue(has_other_tenant_membership(self.staff))

    def test_directe_servicecall_weigert_gedeelde_user(self) -> None:
        TenantStaff.objects.create(
            user=self.user,
            tenant=self.other_tenant,
            role=TenantStaff.ROLE_BAKER,
        )

        with self.assertRaisesMessage(ValidationError, "ook bij een andere bakkerij"):
            reset_totp(staff=self.staff, tenant=self.tenant, actor=self.user)

        self.assert_security_state_untouched()

    def test_directe_servicecall_weigert_verkeerde_tenantcontext(self) -> None:
        with self.assertRaisesMessage(ValidationError, "Medewerker niet gevonden"):
            reset_totp(staff=self.staff, tenant=self.other_tenant, actor=self.other_user)

        self.assert_security_state_untouched()

    def test_directe_servicecall_weigert_actor_zonder_ownerrol(self) -> None:
        baker = User.objects.create_user(username="totp-reset-baker", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=baker,
            tenant=self.tenant,
            role=TenantStaff.ROLE_BAKER,
        )

        with self.assertRaisesMessage(ValidationError, "actieve eigenaar"):
            reset_totp(staff=self.staff, tenant=self.tenant, actor=baker)

        self.assert_security_state_untouched()

    def test_directe_servicecall_weigert_superuser_zonder_ownerrelatie(self) -> None:
        superuser = User.objects.create_superuser(
            username="totp-reset-superuser",
            password="pw",  # noqa: S106
            email="superuser@example.com",
        )

        with self.assertRaisesMessage(ValidationError, "actieve eigenaar"):
            reset_totp(staff=self.staff, tenant=self.tenant, actor=superuser)

        self.assert_security_state_untouched()

    def test_directe_servicecall_weigert_superuser_als_doel(self) -> None:
        target_user = User.objects.create_superuser(
            username="totp-reset-target-superuser",
            password="pw",  # noqa: S106
            email="target-superuser@example.com",
        )
        target_staff = TenantStaff.objects.create(
            user=target_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_BAKER,
        )
        device = TOTPDevice.objects.create(user=target_user, name="default", confirmed=True)
        recovery = TotpRecoveryCode.objects.create(user=target_user, code_hash="superuser")

        with self.assertRaisesMessage(ValidationError, "platformbeheerder"):
            reset_totp(staff=target_staff, tenant=self.tenant, actor=self.user)

        self.assertTrue(TOTPDevice.objects.filter(pk=device.pk).exists())
        self.assertTrue(TotpRecoveryCode.objects.filter(pk=recovery.pk).exists())
        self.assertFalse(
            ActivityLog.objects.filter(
                tenant=self.tenant,
                action="totp_reset_door_eigenaar",
                target_id=target_user.pk,
            ).exists()
        )
