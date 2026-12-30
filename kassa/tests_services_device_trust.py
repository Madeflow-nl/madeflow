"""Tests voor KassaTrustedDevice + device-trust-service.

PLAN_KASSA_PINCODE_LOGIN COMMIT_2. TwoTenantTestCase voor tenant-isolatie.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse

from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import (
    DEVICE_TOKEN_COOKIE,
    REMEMBER_ME_SECONDS,
    enroll_device,
    get_active_device,
    hash_device_token,
    is_trusted,
    may_enroll,
    revoke_all,
    revoke_device,
    set_device_cookie,
)

RAW_TOKEN = "tok_AbCdEf0123456789_balie_tablet"
OTHER_RAW_TOKEN = "tok_ZyXwVu9876543210_andere_tablet"


class EnrollAndTrustTests(TwoTenantTestCase):
    """enroll_device + is_trusted: happy path en fail-closed gedrag."""

    def test_enrolled_device_is_trusted(self) -> None:
        enroll_device(self.tenant, self.user, RAW_TOKEN, label="Balie-tablet")
        self.assertTrue(is_trusted(self.tenant, RAW_TOKEN))

    def test_unknown_token_not_trusted(self) -> None:
        enroll_device(self.tenant, self.user, RAW_TOKEN)
        self.assertFalse(is_trusted(self.tenant, "tok_onbekend"))

    def test_empty_token_not_trusted(self) -> None:
        """Fail-closed: leeg token matcht nooit (geen query nodig)."""
        self.assertFalse(is_trusted(self.tenant, ""))

    def test_raw_token_not_stored_in_db(self) -> None:
        """Alleen de hash komt in de DB; het ruwe token nergens."""
        device = enroll_device(self.tenant, self.user, RAW_TOKEN, label="Balie-tablet")
        device.refresh_from_db()
        self.assertNotEqual(device.device_token_hash, RAW_TOKEN)
        self.assertEqual(device.device_token_hash, hash_device_token(RAW_TOKEN))
        self.assertNotIn(RAW_TOKEN, device.device_token_hash)


class EnrollAlleenMedewerkersTests(TwoTenantTestCase):
    """Vangnet: enroll_device weigert wie geen actieve medewerker van de tenant is."""

    def test_user_zonder_staff_kan_niet_enrollen(self) -> None:
        klant = User.objects.create_user(username="klant", password="x")  # noqa: S106
        with self.assertRaises(PermissionDenied):
            enroll_device(self.tenant, klant, RAW_TOKEN)
        self.assertFalse(KassaTrustedDevice.objects.exists())

    def test_medewerker_van_andere_tenant_kan_niet_enrollen(self) -> None:
        with self.assertRaises(PermissionDenied):
            enroll_device(self.tenant, self.other_user, RAW_TOKEN)

    def test_may_enroll_alleen_actieve_staff_van_deze_tenant(self) -> None:
        self.assertTrue(may_enroll(self.tenant, self.user))
        self.assertFalse(may_enroll(self.tenant, self.other_user))
        self.user.is_active = False
        self.assertFalse(may_enroll(self.tenant, self.user))

    def test_inactieve_medewerker_kan_niet_enrollen(self) -> None:
        self.staff.is_active = False
        self.staff.save(update_fields=["is_active"])
        with self.assertRaises(PermissionDenied):
            enroll_device(self.tenant, self.user, RAW_TOKEN)


class GetActiveDeviceTests(TwoTenantTestCase):
    """get_active_device levert de rij voor de lockout-teller (COMMIT_4)."""

    def test_returns_active_device(self) -> None:
        device = enroll_device(self.tenant, self.user, RAW_TOKEN)
        self.assertEqual(get_active_device(self.tenant, RAW_TOKEN), device)

    def test_empty_or_unknown_token_returns_none(self) -> None:
        enroll_device(self.tenant, self.user, RAW_TOKEN)
        self.assertIsNone(get_active_device(self.tenant, ""))
        self.assertIsNone(get_active_device(self.tenant, "tok_onbekend"))

    def test_revoked_device_returns_none(self) -> None:
        device = enroll_device(self.tenant, self.user, RAW_TOKEN)
        revoke_device(device, actor=self.user)
        self.assertIsNone(get_active_device(self.tenant, RAW_TOKEN))

    def test_other_tenant_token_returns_none(self) -> None:
        enroll_device(self.tenant, self.user, RAW_TOKEN)
        self.assertIsNone(get_active_device(self.other_tenant, RAW_TOKEN))


class RevokeTests(TwoTenantTestCase):
    """Ingetrokken apparaten zijn niet meer vertrouwd (fail-closed)."""

    def test_revoked_device_not_trusted(self) -> None:
        device = enroll_device(self.tenant, self.user, RAW_TOKEN)
        self.assertTrue(is_trusted(self.tenant, RAW_TOKEN))
        revoke_device(device, actor=self.user)
        self.assertFalse(is_trusted(self.tenant, RAW_TOKEN))

    def test_revoke_device_is_idempotent(self) -> None:
        device = enroll_device(self.tenant, self.user, RAW_TOKEN)
        revoke_device(device, actor=self.user)
        first_revoked_at = device.revoked_at
        revoke_device(device, actor=self.user)
        device.refresh_from_db()
        self.assertEqual(device.revoked_at, first_revoked_at)

    def test_revoke_all_trekt_alle_actieve_in(self) -> None:
        enroll_device(self.tenant, self.user, RAW_TOKEN)
        enroll_device(self.tenant, self.user, OTHER_RAW_TOKEN)
        count = revoke_all(self.tenant, actor=self.user)
        self.assertEqual(count, 2)
        self.assertFalse(is_trusted(self.tenant, RAW_TOKEN))
        self.assertFalse(is_trusted(self.tenant, OTHER_RAW_TOKEN))


class TenantIsolationTests(TwoTenantTestCase):
    """Een token van tenant A werkt nooit op tenant B."""

    def test_token_van_tenant_a_niet_vertrouwd_op_tenant_b(self) -> None:
        enroll_device(self.tenant, self.user, RAW_TOKEN)
        self.assertTrue(is_trusted(self.tenant, RAW_TOKEN))
        self.assertFalse(is_trusted(self.other_tenant, RAW_TOKEN))

    def test_revoke_all_raakt_andere_tenant_niet(self) -> None:
        enroll_device(self.tenant, self.user, RAW_TOKEN)
        enroll_device(self.other_tenant, self.other_user, OTHER_RAW_TOKEN)
        revoke_all(self.tenant, actor=self.user)
        self.assertFalse(is_trusted(self.tenant, RAW_TOKEN))
        self.assertTrue(is_trusted(self.other_tenant, OTHER_RAW_TOKEN))

    def test_manager_for_tenant_scope(self) -> None:
        """De manager scope't strikt op tenant (CLAUDE.md tenant-isolatie)."""
        enroll_device(self.tenant, self.user, RAW_TOKEN)
        enroll_device(self.other_tenant, self.other_user, OTHER_RAW_TOKEN)
        self.assertEqual(KassaTrustedDevice.objects.for_tenant(self.tenant).count(), 1)
        self.assertEqual(KassaTrustedDevice.objects.for_tenant(self.other_tenant).count(), 1)


class SetDeviceCookieTests(TwoTenantTestCase):
    """set_device_cookie: de vlaggen waar het vertrouwen van een toestel op leunt.

    Dezelfde helper zet de cookie bij het enrollen en bij het verlengen; lopen die
    uiteen, dan vervangt de browser de bestaande cookie niet en verloopt een
    dagelijks gebruikt toestel alsnog na 90 dagen.
    """

    def test_zet_token_met_volle_geldigheid_en_veilige_vlaggen(self) -> None:
        response = HttpResponse()

        set_device_cookie(response, RAW_TOKEN)

        cookie = response.cookies[DEVICE_TOKEN_COOKIE]
        self.assertEqual(cookie.value, RAW_TOKEN)
        self.assertEqual(int(cookie["max-age"]), REMEMBER_ME_SECONDS)
        self.assertTrue(cookie["secure"])
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")

    def test_verlengen_schrijft_hetzelfde_token_terug(self) -> None:
        """Verlengen is geen nieuw toestel: het token blijft hetzelfde."""
        enroll_device(self.tenant, self.user, RAW_TOKEN)
        response = HttpResponse()

        set_device_cookie(response, RAW_TOKEN)

        self.assertEqual(response.cookies[DEVICE_TOKEN_COOKIE].value, RAW_TOKEN)
        self.assertTrue(is_trusted(self.tenant, RAW_TOKEN))
        self.assertEqual(KassaTrustedDevice.objects.for_tenant(self.tenant).count(), 1)
