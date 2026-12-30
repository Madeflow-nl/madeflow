"""Tests voor de pin_auth-service (set_pin + pin_collision).

PLAN_KASSA_PINCODE_LOGIN COMMIT_3. Service-laag: hash, lockout-reset,
fail-closed botsing, tenant-isolatie.
"""

from __future__ import annotations

from datetime import timedelta

from django.contrib.auth.hashers import check_password
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.http import HttpRequest
from django.test import RequestFactory
from django.utils import timezone

from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, enroll_device, revoke_all
from kassa.services.pin_auth import (
    PIN_LOCKOUT_THRESHOLD,
    PIN_SET_STAFF_THRESHOLD,
    TENANT_PIN_FAIL_THRESHOLD,
    pin_collision,
    register_pin_set_attempt,
    reset_pin,
    set_pin,
    verify_pin,
)


class SetPinTests(TwoTenantTestCase):
    """set_pin hasht, reset lockout en bewaakt uniek-per-tenant fail-closed."""

    def setUp(self) -> None:
        super().setUp()
        self.collega_user = User.objects.create_user(username="collega", password="pw")
        self.collega = TenantStaff.objects.create(
            user=self.collega_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
        )

    def test_pin_wordt_gehasht_opgeslagen(self) -> None:
        set_pin(self.staff, "123456")
        self.staff.refresh_from_db()
        self.assertNotEqual(self.staff.pin_hash, "123456")
        self.assertTrue(check_password("123456", self.staff.pin_hash))
        self.assertEqual(self.staff.login_type, "pin")

    def test_set_pin_reset_lockout_velden(self) -> None:
        self.staff.failed_pin_attempts = 4
        self.staff.pin_locked_until = timezone.now()
        self.staff.save(update_fields=["failed_pin_attempts", "pin_locked_until"])
        set_pin(self.staff, "123456")
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.failed_pin_attempts, 0)
        self.assertIsNone(self.staff.pin_locked_until)

    def test_botsing_raise_en_geen_save(self) -> None:
        """Een al-gebruikte pin -> ValidationError, geen mutatie op staff."""
        set_pin(self.collega, "246810")
        with self.assertRaises(ValidationError):
            set_pin(self.staff, "246810")
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.pin_hash, "")
        self.assertEqual(self.staff.login_type, "password")

    def test_eigen_pin_opnieuw_zetten_mag(self) -> None:
        set_pin(self.staff, "135790")
        # Geen exception bij dezelfde pin opnieuw (exclude self).
        set_pin(self.staff, "135790")
        self.staff.refresh_from_db()
        self.assertTrue(check_password("135790", self.staff.pin_hash))

    def test_reset_pin_wist_pin_en_lockout(self) -> None:
        set_pin(self.staff, "123456")
        self.staff.failed_pin_attempts = 3
        self.staff.save(update_fields=["failed_pin_attempts"])
        reset_pin(self.staff, actor=self.user)
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.pin_hash, "")
        self.assertEqual(self.staff.login_type, "password")
        self.assertEqual(self.staff.failed_pin_attempts, 0)
        # Na reset is de pin weer vrij voor een ander (geen botsing meer).
        self.assertFalse(pin_collision(self.tenant, "123456"))


class PinCollisionIsolationTests(TwoTenantTestCase):
    """pin_collision scope't strikt op de eigen tenant."""

    def test_zelfde_pin_andere_tenant_geen_botsing(self) -> None:
        set_pin(self.other_staff, "246810")
        self.assertFalse(pin_collision(self.tenant, "246810"))
        self.assertTrue(pin_collision(self.other_tenant, "246810"))

    def test_set_pin_zelfde_waarde_in_twee_tenants_mag(self) -> None:
        set_pin(self.staff, "112233")
        # Andere tenant met dezelfde pin: geen botsing, gewoon opgeslagen.
        set_pin(self.other_staff, "112233")
        self.other_staff.refresh_from_db()
        self.assertTrue(check_password("112233", self.other_staff.pin_hash))


class RegisterPinSetAttemptTests(TwoTenantTestCase):
    """register_pin_set_attempt telt per medewerker en sluit na de drempel."""

    def test_drempel_per_medewerker_raakt_andere_bakkerij_niet(self) -> None:
        req = RequestFactory().post("/pin/set/")
        for _ in range(PIN_SET_STAFF_THRESHOLD):
            self.assertTrue(register_pin_set_attempt(self.staff, req))
        self.assertFalse(register_pin_set_attempt(self.staff, req))
        self.assertTrue(register_pin_set_attempt(self.other_staff, req))


class VerifyPinTests(TwoTenantTestCase):
    """verify_pin: device-gate + lockout (per apparaat) + staff-resolutie."""

    TOKEN = "tok_balie_tablet_unlock"

    def setUp(self) -> None:
        super().setUp()
        self.factory = RequestFactory()
        enroll_device(self.tenant, self.user, self.TOKEN, label="Balie-tablet")
        set_pin(self.staff, "123456")

    def _req(self, token: str | None = None) -> HttpRequest:
        req = self.factory.post("/pin/unlock/")
        if token is not None:
            req.COOKIES[DEVICE_TOKEN_COOKIE] = token
        return req

    def _device(self) -> KassaTrustedDevice:
        device: KassaTrustedDevice | None = KassaTrustedDevice.objects.for_tenant(
            self.tenant
        ).first()
        assert device is not None
        return device

    def test_juiste_pin_op_vertrouwd_apparaat_geeft_user(self) -> None:
        user = verify_pin(self._req(self.TOKEN), self.tenant, "123456")
        self.assertEqual(user, self.staff.user)

    def test_onvertrouwd_apparaat_geweigerd(self) -> None:
        # Geen cookie, en een onbekend token: beide fail-closed -> None.
        self.assertIsNone(verify_pin(self._req(), self.tenant, "123456"))
        self.assertIsNone(verify_pin(self._req("tok_onbekend"), self.tenant, "123456"))

    def test_ingetrokken_apparaat_geweigerd(self) -> None:
        revoke_all(self.tenant, actor=self.user)
        self.assertIsNone(verify_pin(self._req(self.TOKEN), self.tenant, "123456"))

    def test_foute_pin_verhoogt_apparaat_teller(self) -> None:
        self.assertIsNone(verify_pin(self._req(self.TOKEN), self.tenant, "000000"))
        self.assertEqual(self._device().failed_unlock_attempts, 1)

    def test_lockout_na_drempel_weigert_ook_juiste_pin(self) -> None:
        for _ in range(PIN_LOCKOUT_THRESHOLD):
            verify_pin(self._req(self.TOKEN), self.tenant, "000000")
        device = self._device()
        self.assertIsNotNone(device.unlock_locked_until)
        # Juiste pin tijdens de cooldown -> alsnog geweigerd.
        self.assertIsNone(verify_pin(self._req(self.TOKEN), self.tenant, "123456"))

    def test_lockout_verlopen_staat_unlock_weer_toe(self) -> None:
        device = self._device()
        device.failed_unlock_attempts = PIN_LOCKOUT_THRESHOLD
        device.unlock_locked_until = timezone.now() - timedelta(minutes=1)
        device.save(update_fields=["failed_unlock_attempts", "unlock_locked_until"])
        user = verify_pin(self._req(self.TOKEN), self.tenant, "123456")
        self.assertEqual(user, self.staff.user)
        self.assertEqual(self._device().failed_unlock_attempts, 0)

    def test_succes_reset_teller_en_zet_last_seen(self) -> None:
        verify_pin(self._req(self.TOKEN), self.tenant, "000000")  # 1 fout
        verify_pin(self._req(self.TOKEN), self.tenant, "123456")  # succes
        device = self._device()
        self.assertEqual(device.failed_unlock_attempts, 0)
        self.assertIsNotNone(device.last_seen_at)

    def test_tenant_isolatie_token_werkt_niet_op_andere_tenant(self) -> None:
        # Token van bakkerij A op bakkerij B -> geen actief apparaat -> None.
        self.assertIsNone(verify_pin(self._req(self.TOKEN), self.other_tenant, "123456"))


class VerifyPinActiefEnTenantremTests(TwoTenantTestCase):
    """BakteamROOD okt 2026 (BTR-2026-0003): een pincode van een oud-medewerker werkt
    niet meer, en pincodes raden loopt vast op een rem per bakkerij, ook als de
    rader steeds een nieuw apparaat vertrouwt (de teller per apparaat begint dan
    weer bij nul)."""

    def setUp(self) -> None:
        super().setUp()
        self.factory = RequestFactory()
        self.ex_user = User.objects.create_user(username="ex", password="x")  # noqa: S106
        self.ex_staff = TenantStaff.objects.create(
            user=self.ex_user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        set_pin(self.ex_staff, "654321")
        self._tokens = 0

    def _nieuw_apparaat(self, tenant: object = None, user: User | None = None) -> HttpRequest:
        self._tokens += 1
        token = f"tok_apparaat_{self._tokens}"
        enroll_device(tenant or self.tenant, user or self.user, token)  # type: ignore[arg-type]
        req = self.factory.post("/pin/unlock/")
        req.COOKIES[DEVICE_TOKEN_COOKIE] = token
        return req

    def test_inactieve_staff_pin_geweigerd(self) -> None:
        self.ex_staff.is_active = False
        self.ex_staff.save(update_fields=["is_active"])
        self.assertIsNone(verify_pin(self._nieuw_apparaat(), self.tenant, "654321"))

    def test_inactieve_user_pin_geweigerd(self) -> None:
        self.ex_user.is_active = False
        self.ex_user.save(update_fields=["is_active"])
        self.assertIsNone(verify_pin(self._nieuw_apparaat(), self.tenant, "654321"))

    def test_tenantrem_over_meerdere_apparaten(self) -> None:
        # Steeds een nieuw apparaat: de teller per apparaat raakt nooit de drempel.
        for _ in range(TENANT_PIN_FAIL_THRESHOLD):
            self.assertIsNone(verify_pin(self._nieuw_apparaat(), self.tenant, "000000"))
        # Daarna weigert de bakkerij ook de juiste pincode tot het venster voorbij is.
        self.assertIsNone(verify_pin(self._nieuw_apparaat(), self.tenant, "654321"))

    def test_tenant_pin_locked_volgt_de_teller(self) -> None:
        from kassa.services.pin_auth import tenant_pin_locked

        self.assertFalse(tenant_pin_locked(self.tenant))
        for _ in range(TENANT_PIN_FAIL_THRESHOLD):
            verify_pin(self._nieuw_apparaat(), self.tenant, "000000")
        self.assertTrue(tenant_pin_locked(self.tenant))
        self.assertFalse(tenant_pin_locked(self.other_tenant))

    def test_tenantrem_raakt_andere_bakkerij_niet(self) -> None:
        for _ in range(TENANT_PIN_FAIL_THRESHOLD):
            verify_pin(self._nieuw_apparaat(), self.tenant, "000000")
        set_pin(self.other_staff, "777777")
        req = self._nieuw_apparaat(self.other_tenant, self.other_user)
        self.assertEqual(verify_pin(req, self.other_tenant, "777777"), self.other_user)
