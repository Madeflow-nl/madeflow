"""Bestaande echte sessies respecteren User-deactivatie bij beide backends."""

from django.test import Client
from django.urls import reverse

from accounts.auth_backends import VoornaamBackend
from core.test_base import MadeFlowTestCase


class SessionDeactivationTests(MadeFlowTestCase):
    def test_backend_herstelt_alleen_actieve_gebruiker(self) -> None:
        backend = VoornaamBackend()
        self.assertEqual(backend.get_user(self.user.pk), self.user)
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self.assertIsNone(backend.get_user(self.user.pk))
        self.assertIsNone(backend.get_user(-1))

    def test_bestaande_sessie_verliest_django_en_api_toegang(self) -> None:
        for backend in (
            "accounts.auth_backends.VoornaamBackend",
            "django.contrib.auth.backends.ModelBackend",
        ):
            with self.subTest(backend=backend):
                self.user.is_active = True
                self.user.save(update_fields=["is_active"])
                client = Client()
                client.force_login(self.user, backend=backend)
                self.assertEqual(client.get(reverse("customers:list")).status_code, 200)
                self.assertEqual(client.get("/api/order-schedules/").status_code, 200)
                self.user.is_active = False
                self.user.save(update_fields=["is_active"])
                self.assertEqual(client.get(reverse("customers:list")).status_code, 302)
                self.assertEqual(client.get("/api/order-schedules/").status_code, 403)
                self.staff.refresh_from_db()
                self.assertTrue(self.staff.is_active)
