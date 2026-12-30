"""Tests voor de lockout-pagina (shop + backoffice) en cooloff-tijd-berekening."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from axes.models import AccessAttempt
from django.contrib.auth.models import AnonymousUser
from django.http import HttpRequest
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from accounts.views.tokens import _axes_cooloff_minutes_remaining, axes_lockout_response
from core.test_base import MadeFlowTestCase


def _make_attempt(ip: str, attempt_time: object) -> AccessAttempt:
    """AccessAttempt.attempt_time heeft auto_now=True, dus alleen via .update() omzeilbaar."""
    attempt = AccessAttempt.objects.create(
        ip_address=ip,
        user_agent="test",
        http_accept="*/*",
        path_info="/",
        get_data="",
        post_data="",
        failures_since_start=5,
    )
    AccessAttempt.objects.filter(pk=attempt.pk).update(attempt_time=attempt_time)
    attempt.refresh_from_db()
    return attempt


class CooloffMinutesRemainingTest(TestCase):
    def setUp(self) -> None:
        self.rf = RequestFactory()

    @override_settings(AXES_COOLOFF_TIME=0.25)
    def test_returns_remaining_minutes_from_latest_attempt(self) -> None:
        """5 min geleden gefaald, cooloff = 15 min → 10 min wachten."""
        _make_attempt("203.0.113.30", timezone.now() - timedelta(minutes=5))
        request = self.rf.post("/account/login/", HTTP_CF_CONNECTING_IP="203.0.113.30")
        self.assertIn(_axes_cooloff_minutes_remaining(request), (10, 11))

    @override_settings(AXES_COOLOFF_TIME=0.25)
    def test_returns_one_when_cooloff_expired(self) -> None:
        """Cooloff voorbij maar record niet opgeruimd: laat 1 minuut zien, geen 0 of negatief."""
        _make_attempt("203.0.113.30", timezone.now() - timedelta(hours=1))
        request = self.rf.post("/account/login/", HTTP_CF_CONNECTING_IP="203.0.113.30")
        self.assertEqual(_axes_cooloff_minutes_remaining(request), 1)

    @override_settings(AXES_COOLOFF_TIME=0.25)
    def test_returns_fallback_when_no_attempts_recorded(self) -> None:
        """Geen AccessAttempt match: gebruik volle cooloff als fallback."""
        request = self.rf.post("/account/login/", HTTP_CF_CONNECTING_IP="203.0.113.30")
        self.assertEqual(_axes_cooloff_minutes_remaining(request), 15)

    @override_settings(AXES_COOLOFF_TIME=0.25)
    def test_returns_fallback_when_ip_missing(self) -> None:
        """Geen IP detecteerbaar: gebruik volle cooloff."""
        request = self.rf.post("/account/login/")
        self.assertEqual(_axes_cooloff_minutes_remaining(request), 15)


def _request_with_anon_user(rf: RequestFactory, path: str) -> HttpRequest:
    """RequestFactory zet geen user; context-processors hebben request.user nodig."""
    request = rf.post(path)
    request.user = AnonymousUser()
    return request


@override_settings(ROOT_URLCONF="shop.urls")
class AxesLockoutResponseShopTest(TestCase):
    def setUp(self) -> None:
        self.rf = RequestFactory()

    @patch("accounts.views.tokens._axes_cooloff_minutes_remaining", return_value=12)
    def test_shop_path_renders_shop_template(self, _mock: object) -> None:
        """/account/... gaat naar webshop-stijl lockout-pagina."""
        response = axes_lockout_response(_request_with_anon_user(self.rf, "/account/login/"))
        self.assertEqual(response.status_code, 429)
        self.assertIn(b"Tijdelijk geblokkeerd", response.content)
        self.assertIn(b"12 minuten", response.content)

    @patch("accounts.views.tokens._axes_cooloff_minutes_remaining", return_value=1)
    def test_minuut_singular_when_one(self, _mock: object) -> None:
        """1 minuut (enkelvoud), niet '1 minuten'."""
        response = axes_lockout_response(_request_with_anon_user(self.rf, "/account/login/"))
        self.assertIn(b"1 minuut", response.content)
        self.assertNotIn(b"1 minuten", response.content)


class AxesLockoutResponseBackofficeTest(TestCase):
    def setUp(self) -> None:
        self.rf = RequestFactory()

    @patch("accounts.views.tokens._axes_cooloff_minutes_remaining", return_value=10)
    def test_backoffice_path_renders_backoffice_template(self, _mock: object) -> None:
        """/login/ (backoffice) krijgt backoffice-template, niet de webshop-stijl."""
        response = axes_lockout_response(_request_with_anon_user(self.rf, "/login/"))
        self.assertEqual(response.status_code, 429)
        self.assertIn(b"Tijdelijk geblokkeerd", response.content)
        self.assertIn(b"powered by", response.content)  # uniek voor backoffice-template


class AxesProtectedLoginViewsTest(MadeFlowTestCase):
    """Borgt dat de backoffice- EN kassa-login door axes_dispatch beschermd zijn.

    axes_dispatch blokkeert wanneer ``AxesProxyHandler.is_allowed`` False geeft;
    door dat te patchen testen we deterministisch dat een geblokkeerd verzoek de
    429-lockout krijgt i.p.v. het login-formulier. De test faalt zodra de
    axes_dispatch-wrap van een login-view verdwijnt. (De end-to-end '6x fout ->
    lock' blijft lastig via de test-client, zie de @skip in test_auth.py; deze
    test dekt juist de wiring.)
    """

    @patch("axes.handlers.proxy.AxesProxyHandler.is_allowed", return_value=False)
    def test_backoffice_login_blocked_when_axes_locked(self, _mock: object) -> None:
        response = self.client.post("/login/", {"username": "x@test.com", "password": "wrong"})
        self.assertEqual(response.status_code, 429)

    @override_settings(ROOT_URLCONF="kassa.urls")
    @patch("axes.handlers.proxy.AxesProxyHandler.is_allowed", return_value=False)
    def test_kassa_login_blocked_when_axes_locked(self, _mock: object) -> None:
        response = self.client.post("/login/", {"username": "x@test.com", "password": "wrong"})
        self.assertEqual(response.status_code, 429)

    @patch("axes.handlers.proxy.AxesProxyHandler.is_allowed", return_value=False)
    def test_admin_login_blocked_when_axes_locked(self, _mock: object) -> None:
        """PlatformAdminSite.login (docs/audit/REDTEAM_2026-08-19.md R2) is nu ook

        axes_dispatch-gewrapt (core/admin.py PlatformAdminSite.get_urls). Zonder
        die wrap kon onbeperkt op /admin/login/ gebrute-forced worden.
        """
        response = self.client.post(
            "/admin/login/", {"username": "x@test.com", "password": "wrong"}
        )
        self.assertEqual(response.status_code, 429)


@override_settings(RATELIMIT_ENABLE=True)
class AdminLoginRateLimitTest(MadeFlowTestCase):
    """/admin/login/ is nu óók per-IP ratelimited (R2), naast de axes-lockout.

    Axes lockt op (username, ip_address) (``AXES_LOCKOUT_PARAMETERS``); een
    aanvaller die per poging een ander (geraden) superuser-e-mailadres probeert
    ontwijkt die per-username-teller. De ratelimit dekt dat scenario: elke
    poging gebruikt een ander username maar dezelfde IP, zodat alleen de
    ratelimit (niet axes) de 21e request blokkeert.
    """

    def test_twenty_first_admin_login_post_from_same_ip_is_blocked(self) -> None:
        for i in range(20):
            response = self.client.post(
                "/admin/login/",
                {"username": f"geen-superuser-{i}@test.com", "password": "wrong"},
            )
            self.assertNotEqual(
                response.status_code,
                403,
                f"Request {i + 1} zou nog niet geratelimit moeten zijn",
            )
        response = self.client.post(
            "/admin/login/", {"username": "geen-superuser-20@test.com", "password": "wrong"}
        )
        self.assertEqual(response.status_code, 403)
