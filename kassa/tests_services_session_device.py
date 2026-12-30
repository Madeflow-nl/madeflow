"""Intrekken van een gedeeld kassatoestel beëindigt ook bestaande sessies."""

from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, RequestFactory, override_settings

from accounts.services.session_security import KASSA_BINDING_KEY
from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import (
    DEVICE_TOKEN_COOKIE,
    enroll_device,
    revoke_all,
    revoke_device,
)
from kassa.services.pin_auth import set_pin


@override_settings(ALLOWED_HOSTS=["*"])
class DeviceSessionTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "fictieve-bakkerij.test"
        self.tenant.save(update_fields=["domain"])
        TenantRoutingMiddleware.invalidate_cache()
        self.host = "kassa.fictieve-bakkerij.test"
        self.device = enroll_device(self.tenant, self.user, "fictieve-tablet")
        set_pin(self.staff, "123456")

    def pin_login(self) -> Client:
        client = Client()
        client.cookies[DEVICE_TOKEN_COOKIE] = "fictieve-tablet"
        response = client.post("/pin/unlock/", {"pin": "123456"}, HTTP_HOST=self.host)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(client.get("/", HTTP_HOST=self.host).status_code, 200)
        return client

    def test_revoke_blokkeert_bestaande_sessie_ook_zonder_devicecookie_op_andere_host(self) -> None:
        client = self.pin_login()
        copied = Client()
        copied.cookies[settings.SESSION_COOKIE_NAME] = client.cookies[
            settings.SESSION_COOKIE_NAME
        ].value
        second_session = self.pin_login()
        revoke_device(self.device)
        self.assertEqual(
            copied.get("/api/order-schedules/", HTTP_HOST=self.tenant.domain).status_code, 403
        )
        self.assertEqual(second_session.get("/", HTTP_HOST=self.host).status_code, 302)

    def test_remember_login_is_gebonden_gewone_passwordlogin_niet(self) -> None:
        client = Client()
        data = {"username": "testuser", "password": "testpass", "remember_me": "on"}
        self.assertEqual(client.post("/login/", data, HTTP_HOST=self.host).status_code, 302)
        self.assertIn(KASSA_BINDING_KEY, client.session)
        data.pop("remember_me")
        normal = Client()
        normal.cookies[DEVICE_TOKEN_COOKIE] = client.cookies[DEVICE_TOKEN_COOKIE].value
        self.assertEqual(normal.post("/login/", data, HTTP_HOST=self.host).status_code, 302)
        self.assertNotIn(KASSA_BINDING_KEY, normal.session)
        # De kassa-UI redirect al ingelogde users; een echte nieuwe Django-login wist binding.
        self.assertTrue(client.login(username="testuser", password="testpass"))
        self.assertNotIn(KASSA_BINDING_KEY, client.session)
        revoke_all(self.tenant)
        self.assertEqual(client.get("/", HTTP_HOST=self.host).status_code, 200)
        self.assertEqual(normal.get("/", HTTP_HOST=self.host).status_code, 200)

    def test_enroller_deactiveren_trekt_andere_medewerker_niet_in(self) -> None:
        other = User.objects.create_user(username="fictieve-medewerker")
        staff = TenantStaff.objects.create(
            user=other, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        set_pin(staff, "654321")
        client = Client()
        client.cookies[DEVICE_TOKEN_COOKIE] = "fictieve-tablet"
        client.post("/pin/unlock/", {"pin": "654321"}, HTTP_HOST=self.host)
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self.assertEqual(client.get("/", HTTP_HOST=self.host).status_code, 200)
        self.assertEqual(client.session["_auth_user_id"], str(other.pk))

    def test_verwijderd_device_en_late_sessiesave_blijven_ingetrokken(self) -> None:
        client = self.pin_login()
        session = client.session
        self.device.delete()
        session["voorkeur"] = "later opgeslagen"
        session.save()
        self.assertEqual(client.get("/", HTTP_HOST=self.host).status_code, 302)

    def test_andere_devices_en_passwordsessies_blijven_geldig(self) -> None:
        client = self.pin_login()
        other_device = enroll_device(self.tenant, self.user, "ander-fictief-toestel")
        revoke_device(other_device)
        self.assertEqual(client.get("/", HTTP_HOST=self.host).status_code, 200)
        self.assertEqual(self.client.get("/api/order-schedules/").status_code, 200)

    def test_malformed_binding_en_intrekking_tijdens_login_falen_gesloten(self) -> None:
        from kassa.services.device_trust import bind_session_to_device, bound_session_is_current

        request = RequestFactory().get("/")
        request.user = self.user
        request.session = self.client.session
        self.assertTrue(bound_session_is_current(request))
        values: tuple[object, ...] = (
            None,
            {},
            [],
            {"device_id": self.device.pk, "tenant_id": True},
        )
        for value in values:
            request.session[KASSA_BINDING_KEY] = value
            self.assertFalse(bound_session_is_current(request))
        revoke_device(self.device)
        bind_session_to_device(request, self.device)
        self.assertFalse(request.user.is_authenticated)
        self.assertNotIn("_auth_user_id", request.session)
        self.assertEqual(KassaTrustedDevice.objects.filter(pk=self.device.pk).count(), 1)
