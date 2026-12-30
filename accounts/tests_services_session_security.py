"""Permanente intrekking van echte Django-sessies, met fictieve gebruikers."""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.models import User
from django.db import transaction
from django.http import HttpResponse
from django.test import Client, RequestFactory
from django.urls import reverse
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.middleware import OTPMiddleware
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.services.session_security import (
    forget_request_user,
    revoke_user_sessions,
    session_is_current,
    stamp_authenticated_session,
)
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase


class SessionRevocationTests(MadeFlowTestCase):
    def test_intrekking_rolt_mee_terug_met_mislukte_mutatie(self) -> None:
        request = RequestFactory().get("/")
        request.session = self.client.session
        with transaction.atomic():
            revoke_user_sessions(self.user)
            self.assertFalse(session_is_current(request, self.user))
            transaction.set_rollback(True)
        self.assertTrue(session_is_current(request, self.user))
        revoke_user_sessions(self.user)
        self.assertFalse(session_is_current(request, self.user))

    def test_request_verliest_sync_en_async_user_zonder_sessieverlies(self) -> None:
        request = RequestFactory().get("/")
        request.session = self.client.session
        original_key = request.session.session_key
        request.user = self.user
        request._cached_user = self.user  # type: ignore[attr-defined]
        request._acached_user = self.user  # type: ignore[attr-defined]
        forget_request_user(request)
        self.assertFalse(request.user.is_authenticated)
        self.assertFalse(request._cached_user.is_authenticated)  # type: ignore[attr-defined]
        self.assertFalse(request._acached_user.is_authenticated)  # type: ignore[attr-defined]
        self.assertEqual(request.session.session_key, original_key)

    def test_geweigerde_login_wist_ook_reeds_gevulde_authcaches(self) -> None:
        request = RequestFactory().get("/login/")
        request.session = self.client.session
        request.user = self.user
        request._cached_user = self.user  # type: ignore[attr-defined]
        request._acached_user = self.user  # type: ignore[attr-defined]
        # Alleen om een stale object tijdens login na te bootsen; geen revocatieservice.
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        stamp_authenticated_session(request, self.user)
        self.assertFalse(request.user.is_authenticated)
        self.assertFalse(request._cached_user.is_authenticated)  # type: ignore[attr-defined]
        self.assertFalse(request._acached_user.is_authenticated)  # type: ignore[attr-defined]

    def test_verse_login_wist_ook_otp_objectstatus(self) -> None:
        request = RequestFactory().get("/login/")
        request.session = self.client.session
        device = TOTPDevice.objects.create(user=self.user, confirmed=True)
        request.session[DEVICE_ID_SESSION_KEY] = device.persistent_id
        otp = OTPMiddleware(lambda request: HttpResponse())
        request.user = otp._verify_user_sync(request, self.user)
        self.assertTrue(request.user.is_verified())  # type: ignore[union-attr]
        stamp_authenticated_session(request, self.user)
        self.assertFalse(request.user.is_verified())  # type: ignore[union-attr]
        self.assertNotIn(DEVICE_ID_SESSION_KEY, request.session)

    def test_late_sessiesave_maakt_intrekking_niet_ongedaan(self) -> None:
        late_session = self.client.session
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self.user.is_active = True
        self.user.save(update_fields=["is_active"])
        late_session["onschuldige_voorkeur"] = "later opgeslagen"
        late_session.save()
        self.assertEqual(self.client.get(reverse("customers:list")).status_code, 302)

    def test_geen_herleving_na_deactiveren_en_heractiveren(self) -> None:
        for backend in (
            "django.contrib.auth.backends.ModelBackend",
            "accounts.auth_backends.VoornaamBackend",
        ):
            with self.subTest(backend=backend):
                client = Client()
                client.force_login(self.user, backend=backend)
                self.user.is_active = False
                self.user.save(update_fields=["is_active"])
                self.user.is_active = True
                self.user.save(update_fields=["is_active"])
                self.assertEqual(client.get(reverse("customers:list")).status_code, 302)
                self.assertEqual(client.get("/api/order-schedules/").status_code, 403)
                client.force_login(self.user, backend=backend)
                self.assertEqual(client.get(reverse("customers:list")).status_code, 200)

    def test_oude_cookie_wordt_niet_bijgewerkt_door_verse_login(self) -> None:
        copied = Client()
        old_key = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        copied.cookies[settings.SESSION_COOKIE_NAME] = old_key
        self.assertTrue(self.client.login(username="testuser", password="testpass"))
        self.assertNotEqual(self.client.cookies[settings.SESSION_COOKIE_NAME].value, old_key)
        self.assertEqual(copied.get(reverse("customers:list")).status_code, 302)

    def test_verse_login_neemt_oude_otp_verificatie_niet_over(self) -> None:
        device = TOTPDevice.objects.create(user=self.user, confirmed=True)
        session = self.client.session
        session[DEVICE_ID_SESSION_KEY] = device.persistent_id
        session.save()
        self.assertTrue(self.client.login(username="testuser", password="testpass"))
        self.assertNotIn(DEVICE_ID_SESSION_KEY, self.client.session)

    def test_legacy_en_malformed_snapshot_vereisen_echte_login(self) -> None:
        for value in (None, "ongeldig", {"version": 1}):
            with self.subTest(value=value):
                client = Client()
                client.force_login(self.user)
                session = client.session
                session.pop("_auth_security_snapshot", None)
                if value is not None:
                    session["_auth_security_snapshot"] = value
                session.save()
                self.assertEqual(client.get(reverse("customers:list")).status_code, 302)

    def test_inactieve_user_krijgt_geen_later_bruikbare_login(self) -> None:
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        client = Client()
        client.force_login(self.user)
        self.user.is_active = True
        self.user.save(update_fields=["is_active"])
        self.assertEqual(client.get(reverse("customers:list")).status_code, 302)

    def test_profielsave_met_stale_inactive_waarde_trekt_niet_in(self) -> None:
        self.user.is_active = False  # alleen het object, de database blijft actief
        self.user.first_name = "Nieuwe naam"
        self.user.save(update_fields=["first_name"])
        self.assertEqual(self.client.get(reverse("customers:list")).status_code, 200)

    def test_andere_user_houdt_bestaande_sessie(self) -> None:
        other = User.objects.create_user("andere", password="fictief")
        TenantStaff.objects.create(user=other, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        client = Client()
        client.force_login(other)
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self.assertEqual(client.get(reverse("customers:list")).status_code, 200)
