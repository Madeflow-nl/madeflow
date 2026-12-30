"""Mislukte logins blijven bewaard, ook na een geslaagde login (AXES_ENABLE_ACCESS_FAILURE_LOG).

De beveiligingsmelding (docs/features/beveiligingsmeldingen.md) leest
axes_accessfailurelog. Met AXES_RESET_ON_SUCCESS wist axes de teller in
AccessAttempt na een goede login; het faallog moet dat overleven.
"""

from __future__ import annotations

from axes.models import AccessAttempt, AccessFailureLog
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.signals import user_logged_in
from django.contrib.sessions.backends.db import SessionStore
from django.http import HttpRequest
from django.test import RequestFactory, TestCase


class AxesFailureLogTest(TestCase):
    def setUp(self) -> None:
        self.rf = RequestFactory()
        self.user = get_user_model().objects.create_user(
            username="faallog@example.com",
            email="faallog@example.com",
            password="goed-wachtwoord-123",
        )

    def _request(self) -> HttpRequest:
        request = self.rf.post(
            "/account/login/",
            {"username": "faallog@example.com"},
            HTTP_CF_CONNECTING_IP="203.0.113.44",
            HTTP_USER_AGENT="test",
        )
        request.session = SessionStore()
        return request

    def test_mislukte_login_komt_in_faallog(self) -> None:
        result = authenticate(self._request(), username="faallog@example.com", password="fout")
        self.assertIsNone(result)
        log = AccessFailureLog.objects.get()
        self.assertEqual(log.ip_address, "203.0.113.44")
        self.assertEqual(log.username, "faallog@example.com")

    def test_faallog_blijft_na_geslaagde_login(self) -> None:
        authenticate(self._request(), username="faallog@example.com", password="fout")
        request = self._request()
        user = authenticate(request, username="faallog@example.com", password="goed-wachtwoord-123")
        self.assertIsNotNone(user)
        user_logged_in.send(sender=type(user), request=request, user=user)

        self.assertFalse(AccessAttempt.objects.filter(failures_since_start__gt=0).exists())
        self.assertEqual(AccessFailureLog.objects.count(), 1)
