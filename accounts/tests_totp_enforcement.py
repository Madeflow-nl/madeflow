"""Tests voor de TOTP-enforcement-gate (COMMIT_08b / A2-3b).

De middleware-gate: in-scope onverifieerd → redirect; exempt/verified → door. De
scope-service (``requires_totp``) wordt apart getest in ``tests_services_totp_scope``.
De gate staat in test-settings uit; deze tests zetten 'm aan.
"""

from __future__ import annotations

from django.conf import settings
from django.http import HttpResponse
from django.test import RequestFactory, override_settings
from django.urls import reverse
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.middleware_totp import TotpEnforcementMiddleware
from accounts.services.totp_trust import make_trust_token
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase


def _valid_token(device: TOTPDevice) -> str:
    value = totp(device.bin_key, step=device.step, t0=device.t0, digits=device.digits)
    return str(value).zfill(device.digits)


@override_settings(TOTP_ENFORCEMENT_ENABLED=True)
class TotpEnforcementGateTests(MadeFlowTestCase):
    """De middleware-gate redirect in-scope onverifieerde staff naar 2FA.

    Test-tenant (pk=1) is door de seed-migratie op ``totp_active=True`` gezet, dus de
    eigenaar valt in scope.
    """

    def test_unverified_owner_redirected_to_enroll(self) -> None:
        # Owner zonder device → naar enroll, en de bestemming wordt bewaard.
        response = self.client.get(reverse("orders:list"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], reverse("totp-enroll"))
        self.assertEqual(self.client.session["totp_next"], reverse("orders:list"))

    def test_unverified_owner_with_device_redirected_to_verify(self) -> None:
        TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        response = self.client.get(reverse("orders:list"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], reverse("totp-verify"))

    def test_verified_session_passes(self) -> None:
        device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        # Verifieer (markeert de sessie); de verify-route is exempt.
        self.client.post(reverse("totp-verify"), {"code": _valid_token(device)})
        self.assertIn(DEVICE_ID_SESSION_KEY, self.client.session)
        response = self.client.get(reverse("orders:list"))
        self.assertEqual(response.status_code, 200)

    def test_exempt_paths_not_gated(self) -> None:
        # De 2FA-pagina's zelf en de login zijn exempt (anders een redirect-lus).
        self.assertEqual(self.client.get(reverse("totp-enroll")).status_code, 200)

    def test_cashier_not_gated(self) -> None:
        self.staff.role = TenantStaff.ROLE_CASHIER
        self.staff.save(update_fields=["role"])
        self.client.force_login(self.user)
        response = self.client.get(reverse("orders:list"))
        self.assertEqual(response.status_code, 200)

    def test_master_off_not_gated(self) -> None:
        # Hoofdschakelaar uit -> gate laat door (bewuste, gelogde risk-acceptance).
        self.tenant.totp_active = False
        self.tenant.save(update_fields=["totp_active"])
        response = self.client.get(reverse("orders:list"))
        self.assertEqual(response.status_code, 200)

    def test_redirect_target_honoured_after_verify(self) -> None:
        device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        self.client.get(reverse("orders:list"))  # zet totp_next
        response = self.client.post(reverse("totp-verify"), {"code": _valid_token(device)})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], reverse("orders:list"))

    def test_achtergrondverzoek_overschrijft_de_bestemming_niet(self) -> None:
        """24 nov 2026: na 2FA toonde de kassa de broncode van offline-sw.js."""
        device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        self.client.get(reverse("orders:list"), headers={"Sec-Fetch-Mode": "navigate"})
        # De update-check van de service worker terwijl de 2FA-stap open staat.
        self.client.get("/offline-sw.js", headers={"Service-Worker": "script"})
        self.client.get(reverse("orders:list"), headers={"Sec-Fetch-Mode": "cors"})
        self.assertEqual(self.client.session["totp_next"], reverse("orders:list"))
        response = self.client.post(reverse("totp-verify"), {"code": _valid_token(device)})
        self.assertEqual(response.headers["Location"], reverse("orders:list"))

    def test_post_zet_geen_bestemming(self) -> None:
        self.client.post(reverse("orders:list"))
        self.assertNotIn("totp_next", self.client.session)

    def test_script_als_bestemming_valt_terug_op_de_landing(self) -> None:
        device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        session = self.client.session
        session["totp_next"] = "/offline-sw.js"
        session.save()
        response = self.client.post(reverse("totp-verify"), {"code": _valid_token(device)})
        self.assertEqual(response.headers["Location"], settings.LOGIN_REDIRECT_URL)

    def test_trusted_device_skips_gate(self) -> None:
        TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        self.client.cookies[settings.TOTP_TRUST_COOKIE] = make_trust_token(
            self.user, self.tenant.pk
        )
        response = self.client.get(reverse("orders:list"))
        self.assertEqual(response.status_code, 200)

    def test_verify_with_trust_sets_cookie(self) -> None:
        device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        response = self.client.post(
            reverse("totp-verify"), {"code": _valid_token(device), "trust_device": "on"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn(settings.TOTP_TRUST_COOKIE, response.cookies)
        self.assertTrue(response.cookies[settings.TOTP_TRUST_COOKIE].value)

    def test_verify_without_trust_sets_no_cookie(self) -> None:
        device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        response = self.client.post(reverse("totp-verify"), {"code": _valid_token(device)})
        self.assertNotIn(settings.TOTP_TRUST_COOKIE, response.cookies)


@override_settings(TOTP_ENFORCEMENT_ENABLED=True)
class TotpKassaHostExemptionTests(MadeFlowTestCase):
    """De kassa-host (urlconf 'kassa.urls') is exempt, ook op gedeelde API-paden.

    Regressie 2.54.0: de kassa doet XHR naar /orders/api/... (geen /kassa/-prefix), dus de
    pad-exemptie ving 'm niet; in-scope staff werd naar 2FA geredirect (302 -> 404 op de
    kassa-host) en de kassa lag eruit. De host-exemptie vangt elke kassa-request.
    """

    def _enforce_for(self, urlconf: str) -> bool:
        request = RequestFactory().get("/orders/api/list/")
        request.user = self.user
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.urlconf = urlconf  # type: ignore[attr-defined]
        # OTPMiddleware zet is_verified normaal op de request.user.
        request.user.is_verified = lambda: False  # type: ignore[attr-defined]
        middleware = TotpEnforcementMiddleware(lambda r: HttpResponse())
        return middleware._should_enforce(request)

    def test_kassa_host_not_enforced_on_shared_api_path(self) -> None:
        self.assertFalse(self._enforce_for("kassa.urls"))

    def test_backoffice_host_still_enforced(self) -> None:
        # Contrast: zelfde in-scope onverifieerde owner op de backoffice-urlconf wordt wél
        # geforceerd, zodat aantoonbaar de host-exemptie het verschil maakt.
        self.assertTrue(self._enforce_for("bakery_backoffice.urls"))


@override_settings(TOTP_ENFORCEMENT_ENABLED=True)
class AdminTotpGateTests(MadeFlowTestCase):
    """``/admin/`` is niet langer TOTP-exempt (docs/audit/REDTEAM_2026-08-19.md R2).

    Een superuser die via ``/admin/login/`` binnenkomt kreeg voorheen cross-tenant
    admin-toegang zonder tweede factor, terwijl ``requires_totp()`` superusers
    altijd meeneemt (``accounts/services/totp_scope.py``). De kassa-host-exemptie
    blijft ongewijzigd (die staat los van de ``/admin/``-prefix).
    """

    def _enforce_for(self, path: str, urlconf: str = "bakery_backoffice.urls") -> bool:
        request = RequestFactory().get(path)
        request.user = self.user
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.urlconf = urlconf  # type: ignore[attr-defined]
        request.user.is_verified = lambda: False  # type: ignore[attr-defined]
        middleware = TotpEnforcementMiddleware(lambda r: HttpResponse())
        return middleware._should_enforce(request)

    def test_unverified_superuser_gated_on_admin_index(self) -> None:
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        self.assertTrue(self._enforce_for("/admin/"))

    def test_unverified_superuser_get_redirected_end_to_end(self) -> None:
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        response = self.client.get("/admin/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], reverse("totp-enroll"))

    def test_admin_not_gated_on_kassa_host_exemption(self) -> None:
        # De kassa-host-exemptie is host-breed (urlconf), niet pad-specifiek, en
        # blijft dus onveranderd van kracht ook al is "/admin/" geen pad-exemptie meer.
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        self.assertFalse(self._enforce_for("/admin/", urlconf="kassa.urls"))

    def test_non_superuser_owner_still_gated_on_admin_path(self) -> None:
        # Ongewijzigd gedrag: elke in-scope staff (hier owner) valt onder de gate,
        # los van de admin-toegangsweigering zelf (die zit in has_permission()).
        self.assertTrue(self._enforce_for("/admin/"))


class SessionPolicyTests(MadeFlowTestCase):
    def test_session_cookie_age_is_fourteen_days(self) -> None:
        self.assertEqual(settings.SESSION_COOKIE_AGE, 60 * 60 * 24 * 14)


@override_settings(TOTP_ENFORCEMENT_ENABLED=True)
class NotificationsTotpGateTests(MadeFlowTestCase):
    """``/notifications/`` is alleen nog voor de webhook-routes TOTP-exempt (R12).

    ``/notifications/niet-verzonden/`` (recipients, klantnaam, ordernummer) en de
    resend-API zijn staff-pagina's; staff met alleen een wachtwoord mocht die lezen
    omdat de hele prefix exempt stond (docs/audit/REDTEAM_2026-08-19.md R12).
    """

    def _enforce_for(self, path: str) -> bool:
        request = RequestFactory().get(path)
        request.user = self.user
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.urlconf = "bakery_backoffice.urls"  # type: ignore[attr-defined]
        request.user.is_verified = lambda: False  # type: ignore[attr-defined]
        middleware = TotpEnforcementMiddleware(lambda r: HttpResponse())
        return middleware._should_enforce(request)

    def test_dead_letter_list_is_gated(self) -> None:
        self.assertTrue(self._enforce_for("/notifications/niet-verzonden/"))

    def test_dead_letter_resend_is_gated(self) -> None:
        self.assertTrue(self._enforce_for("/notifications/dead-letter/1/resend/"))

    def test_webhooks_stay_exempt(self) -> None:
        self.assertFalse(self._enforce_for("/notifications/webhooks/mailgun/"))
        self.assertFalse(self._enforce_for("/notifications/webhooks/postmark/"))
