"""Persoonlijke trust en herstel mogen oude sessies niet opnieuw toegang geven."""

from copy import deepcopy

from django.conf import settings
from django.core import signing
from django.test import Client, RequestFactory
from django.urls import reverse
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import TotpRecoveryCode
from accounts.services.session_security import KASSA_BINDING_KEY, SNAPSHOT_KEY, revoke_user_sessions
from accounts.services.totp import reset_totp
from accounts.services.totp_recovery import consume_code, generate_codes
from accounts.services.totp_trust import device_is_trusted, make_trust_token
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase


class TrustRevocationTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)

    def trusted(self, token: str) -> bool:
        request = RequestFactory().get("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.COOKIES[settings.TOTP_TRUST_COOKIE] = token
        return device_is_trusted(request, self.user)

    def test_deactiveren_heractiveren_herstelt_geen_persoonlijke_trust(self) -> None:
        token = make_trust_token(self.user, self.tenant.pk)
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self.user.is_active = True
        self.user.save(update_fields=["is_active"])
        self.assertFalse(self.trusted(token))

    def test_wachtwoordwijziging_trekt_trust_in_ook_met_stale_user(self) -> None:
        token = make_trust_token(self.user, self.tenant.pk)
        fresh = type(self.user).objects.get(pk=self.user.pk)
        fresh.set_password("ander-fictief-wachtwoord")
        fresh.save(update_fields=["password"])
        self.assertFalse(self.trusted(token))

    def test_staffrol_terugzetten_herstelt_geen_trust(self) -> None:
        token = make_trust_token(self.user, self.tenant.pk)
        for role in (TenantStaff.ROLE_CASHIER, TenantStaff.ROLE_OWNER):
            self.staff.role = role
            self.staff.save(update_fields=["role"])
        self.assertFalse(self.trusted(token))

    def test_reset_blokkeert_oude_sessie_ook_op_enrollmentroute(self) -> None:
        reset_totp(staff=self.staff, tenant=self.tenant, actor=self.user)
        response = self.client.get(reverse("totp-enroll"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.headers["Location"])
        self.assertFalse(TOTPDevice.objects.filter(user=self.user).exists())
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("totp-enroll")).status_code, 200)

    def test_herstelcode_behoudt_alleen_zojuist_bewezen_sessie(self) -> None:
        other = Client()
        other.force_login(self.user)
        old_key = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        copied = Client()
        copied.cookies[settings.SESSION_COOKIE_NAME] = old_key
        token = make_trust_token(self.user, self.tenant.pk)
        code = generate_codes(self.user)[0]
        response = self.client.post(reverse("totp-recovery-login"), {"code": code})
        self.assertEqual(response.status_code, 302)
        self.assertNotEqual(self.client.cookies[settings.SESSION_COOKIE_NAME].value, old_key)
        self.assertIn(DEVICE_ID_SESSION_KEY, self.client.session)
        self.assertEqual(self.client.get(reverse("customers:list")).status_code, 200)
        for client in (other, copied):
            self.assertEqual(client.get(reverse("customers:list")).status_code, 302)
        self.assertFalse(self.trusted(token))
        self.assertFalse(consume_code(self.user, code))

    def test_ongeldige_herstelcode_trekt_niets_in(self) -> None:
        self.assertFalse(consume_code(self.user, "fictief-ongeldig"))
        self.assertEqual(self.client.get(reverse("customers:list")).status_code, 200)

    def test_late_trust_response_neemt_nieuwe_generatie_niet_over(self) -> None:
        snapshot = deepcopy(self.client.session[SNAPSHOT_KEY])
        revoke_user_sessions(self.user)
        token = make_trust_token(self.user, self.tenant.pk, session_snapshot=snapshot)
        self.assertFalse(self.trusted(token))
        self.client.force_login(self.user)
        fresh = make_trust_token(
            self.user, self.tenant.pk, session_snapshot=self.client.session[SNAPSHOT_KEY]
        )
        self.assertTrue(self.trusted(fresh))

    def test_v2_cookie_blijft_ongeldig(self) -> None:
        token = signing.dumps(
            {
                "uid": self.user.pk,
                "tid": self.tenant.pk,
                "did": self.device.pk,
                "scope": "totp_trust",
            },
            salt="accounts.totp_trust.v2",
        )
        self.assertFalse(self.trusted(token))

    def test_late_enrollment_request_maakt_na_reset_geen_nieuwe_qr(self) -> None:
        from accounts.views.totp import totp_enroll

        request = RequestFactory().get("/account/2fa/instellen/")
        request.user = self.user
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.session = self.client.session
        reset_totp(staff=self.staff, tenant=self.tenant, actor=self.user)
        response = totp_enroll(request)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.headers["Location"])
        self.assertFalse(TOTPDevice.objects.filter(user=self.user).exists())

    def test_late_recovery_request_overschrijft_geen_intrekking(self) -> None:
        from accounts.views.totp import totp_recovery_login

        code = generate_codes(self.user)[0]
        request = RequestFactory().post("/account/2fa/herstel/", {"code": code})
        request.user = self.user
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.session = self.client.session
        revoke_user_sessions(self.user)
        response = totp_recovery_login(request)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.headers["Location"])
        self.assertFalse(
            TotpRecoveryCode.objects.filter(user=self.user, used_at__isnull=False).exists()
        )


class RecoveryScopeTests(TwoTenantTestCase):
    def test_late_tenantintrekking_wist_geen_andere_sessiescope(self) -> None:
        from accounts.views.totp import totp_enroll

        request = RequestFactory().get("/account/2fa/instellen/")
        request.user = self.user
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.session = self.client.session
        key = request.session.session_key
        self.staff.is_active = False
        self.staff.save(update_fields=["is_active"])
        response = totp_enroll(request)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(request.user.is_authenticated)
        self.assertEqual(request.session.session_key, key)
        self.assertEqual(request.session["_auth_user_id"], str(self.user.pk))

    def test_herstel_vernieuwt_geen_ingetrokken_andere_tenant_of_apparaatbinding(self) -> None:
        second = TenantStaff.objects.create(
            user=self.user, tenant=self.other_tenant, role=TenantStaff.ROLE_OWNER
        )
        TOTPDevice.objects.create(user=self.user, confirmed=True)
        self.client.force_login(self.user)
        # Fictieve binding wordt in C6 door de devicegrens gevalideerd.
        from kassa.services.device_trust import enroll_device

        device = enroll_device(self.tenant, self.user, "fictieve-herstelbinding")
        binding = {"device_id": device.pk, "tenant_id": self.tenant.pk}
        session = self.client.session
        session[KASSA_BINDING_KEY] = binding
        session.save()
        second.is_active = False
        second.save(update_fields=["is_active"])
        second.is_active = True
        second.save(update_fields=["is_active"])
        code = generate_codes(self.user)[0]
        response = self.client.post(
            reverse("totp-recovery-login"),
            {"code": code},
            HTTP_HOST=f"backoffice.{self.TENANT_DOMAIN}",
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn(DEVICE_ID_SESSION_KEY, self.client.session)
        self.assertEqual(self.client.session[KASSA_BINDING_KEY], binding)
        self.assertEqual(
            self.client.get("/api/order-schedules/", HTTP_HOST=self.TENANT_DOMAIN).status_code, 200
        )
        self.assertEqual(
            self.client.get("/api/order-schedules/", HTTP_HOST=self.OTHER_DOMAIN).status_code, 403
        )
