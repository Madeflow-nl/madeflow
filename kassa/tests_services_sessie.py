"""Tests: de kassasessie loopt mee met het gebruik (kassa/services/sessie.py)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from django.contrib.auth.models import AnonymousUser, User
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.test import Client, RequestFactory, override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.services.sessie import (
    VERVERS_NA_SECONDEN,
    VERVERST_OP_KEY,
    ververs_kassa_sessie,
)

NU = 1_800_000_000.0


class VerversKassaSessieTests(MadeFlowTestCase):
    def _request(
        self, method: str = "POST", path: str = "/api/checkout/", urlconf: str = "kassa.urls"
    ) -> Any:
        request = getattr(RequestFactory(), method.lower())(path)
        request.urlconf = urlconf
        request.user = self.user
        request.session = SessionStore()
        return request

    def test_schrijvend_verzoek_ververst_de_sessie(self) -> None:
        request = self._request()
        self.assertTrue(ververs_kassa_sessie(request, nu=NU))
        self.assertEqual(request.session[VERVERST_OP_KEY], int(NU))
        self.assertTrue(request.session.modified)

    def test_kassascherm_laden_ververst_de_sessie(self) -> None:
        request = self._request("GET", "/")
        self.assertTrue(ververs_kassa_sessie(request, nu=NU))

    def test_achtergrond_poll_ververst_niet(self) -> None:
        request = self._request("GET", "/api/reserveringen/meldingen/")
        self.assertFalse(ververs_kassa_sessie(request, nu=NU))
        self.assertNotIn(VERVERST_OP_KEY, request.session)

    def test_binnen_een_dag_niet_opnieuw(self) -> None:
        request = self._request()
        request.session[VERVERST_OP_KEY] = int(NU)
        request.session.modified = False
        self.assertFalse(ververs_kassa_sessie(request, nu=NU + VERVERS_NA_SECONDEN - 1))
        self.assertFalse(request.session.modified)

    def test_na_een_dag_wel_opnieuw(self) -> None:
        request = self._request()
        request.session[VERVERST_OP_KEY] = int(NU)
        self.assertTrue(ververs_kassa_sessie(request, nu=NU + VERVERS_NA_SECONDEN))
        self.assertEqual(request.session[VERVERST_OP_KEY], int(NU + VERVERS_NA_SECONDEN))

    def test_buiten_de_kassa_host_niet(self) -> None:
        request = self._request(urlconf="bakery_backoffice.urls")
        self.assertFalse(ververs_kassa_sessie(request, nu=NU))

    def test_niet_ingelogd_niet(self) -> None:
        request = self._request()
        request.user = AnonymousUser()
        self.assertFalse(ververs_kassa_sessie(request, nu=NU))

    def test_sessie_tot_browser_sluit_blijft_ongemoeid(self) -> None:
        request = self._request()
        request.session.set_expiry(0)
        request.session.modified = False
        self.assertFalse(ververs_kassa_sessie(request, nu=NU))
        self.assertNotIn(VERVERST_OP_KEY, request.session)


@override_settings(ALLOWED_HOSTS=["*"])
class KassaSessieMiddlewareTests(MadeFlowTestCase):
    """Door de hele keten: een bijna verlopen sessie krijgt bij gebruik een nieuwe einddatum."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        cashier = User.objects.create_user(username="cashier", password="cashierpass")  # noqa: S106
        TenantStaff.objects.create(user=cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        self.client = Client()
        self.client.login(username="cashier", password="cashierpass")  # noqa: S106
        # "Onthoud mij"-vorm: een sessie met een eigen looptijd, zoals op de kassa.
        sessie = self.client.session
        sessie.set_expiry(14 * 24 * 60 * 60)
        sessie.save()
        self.sessie_key = sessie.session_key

    def _bijna_verlopen(self) -> None:
        Session.objects.filter(session_key=self.sessie_key).update(
            expire_date=timezone.now() + timedelta(minutes=5)
        )

    def _einddatum(self) -> datetime:
        return Session.objects.get(session_key=self.sessie_key).expire_date

    def test_kassascherm_laden_schuift_de_einddatum_op(self) -> None:
        self._bijna_verlopen()
        response = self.client.get("/", HTTP_HOST=self.kassa_host)
        self.assertEqual(response.status_code, 200)
        self.assertGreater(self._einddatum(), timezone.now() + timedelta(days=13))

    def test_poll_schuift_de_einddatum_niet_op(self) -> None:
        self._bijna_verlopen()
        self.client.get("/api/floor/", HTTP_HOST=self.kassa_host)
        self.assertLess(self._einddatum(), timezone.now() + timedelta(minutes=6))

    def test_sessiecheck_ingelogd_geeft_204_en_verlengt_niet(self) -> None:
        self._bijna_verlopen()
        response = self.client.get("/api/sessie/", HTTP_HOST=self.kassa_host)
        self.assertEqual(response.status_code, 204)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertLess(self._einddatum(), timezone.now() + timedelta(minutes=6))

    def test_sessiecheck_verlopen_stuurt_naar_login(self) -> None:
        Session.objects.filter(session_key=self.sessie_key).delete()
        response = self.client.get("/api/sessie/", HTTP_HOST=self.kassa_host)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("/login/"))
