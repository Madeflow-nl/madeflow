"""Unit-tests voor accounts.axes_helpers — username + client IP voor django-axes."""

from __future__ import annotations

from django.test import RequestFactory, TestCase

from accounts.axes_helpers import get_client_ip, get_username


class GetUsernameTest(TestCase):
    def setUp(self) -> None:
        self.rf = RequestFactory()

    def test_reads_email_from_credentials(self) -> None:
        request = self.rf.post("/account/login/")
        result = get_username(request, credentials={"email": "klant@example.nl"})
        self.assertEqual(result, "klant@example.nl")

    def test_reads_username_from_credentials(self) -> None:
        """authenticate(request, username=..., password=...) doorgeeft username-key."""
        request = self.rf.post("/account/login/")
        result = get_username(request, credentials={"username": "klant@example.nl"})
        self.assertEqual(result, "klant@example.nl")

    def test_falls_back_to_post_email_when_no_credentials(self) -> None:
        """Tijdens lockout-precheck heeft axes nog geen credentials, alleen request.POST."""
        request = self.rf.post("/account/login/", {"email": "klant@example.nl"})
        result = get_username(request, credentials=None)
        self.assertEqual(result, "klant@example.nl")

    def test_falls_back_to_post_username_when_no_credentials(self) -> None:
        """Backoffice-login gebruikt 'username' veldnaam, niet 'email'."""
        request = self.rf.post("/login/", {"username": "sanne"})
        result = get_username(request, credentials=None)
        self.assertEqual(result, "sanne")

    def test_post_username_wins_over_extra_email(self) -> None:
        """AUTH-01: een extra 'email'-veld mag de lockout-sleutel niet verleggen."""
        request = self.rf.post("/login/", {"username": "sanne@example.nl", "email": "junk"})
        self.assertEqual(get_username(request, credentials=None), "sanne@example.nl")

    def test_normalises_whitespace_and_case(self) -> None:
        """AUTH-01: precheck (ruwe POST) en telling (gestripte credentials) matchen."""
        request = self.rf.post("/account/login/", {"email": "  Klant@Example.nl "})
        self.assertEqual(get_username(request, credentials=None), "klant@example.nl")
        self.assertEqual(
            get_username(request, credentials={"username": "Klant@Example.nl"}),
            "klant@example.nl",
        )
        self.assertIsNone(get_username(self.rf.post("/login/", {"username": "   "})))

    def test_returns_none_when_nothing_available(self) -> None:
        request = self.rf.post("/account/login/")
        self.assertIsNone(get_username(request, credentials=None))
        self.assertIsNone(get_username(request, credentials={}))


class GetClientIpTest(TestCase):
    def setUp(self) -> None:
        self.rf = RequestFactory()

    def test_prefers_cf_connecting_ip(self) -> None:
        """Cloudflare zet het echte client-IP in CF-Connecting-IP. Meest betrouwbaar."""
        request = self.rf.post(
            "/account/login/",
            HTTP_CF_CONNECTING_IP="203.0.113.30",
            HTTP_X_FORWARDED_FOR="9.9.9.9, 8.8.8.8",
            REMOTE_ADDR="172.18.0.6",
        )
        self.assertEqual(get_client_ip(request), "203.0.113.30")

    def test_spoofed_xff_is_ignored(self) -> None:
        """Fail-closed (B5): zonder CF-header telt X-Forwarded-For NIET mee.

        Een aanvaller die `X-Forwarded-For: 1.2.3.4` zet, mag de axes-sleutel niet
        kunnen roteren; get_client_ip valt op het niet-spoofbare REMOTE_ADDR terug.
        """
        request = self.rf.post(
            "/account/login/",
            HTTP_X_FORWARDED_FOR="1.2.3.4, 9.9.9.9",
            REMOTE_ADDR="172.18.0.6",
        )
        self.assertEqual(get_client_ip(request), "172.18.0.6")

    def test_falls_back_to_remote_addr(self) -> None:
        """Geen CF-header (bv. dev/test): direct REMOTE_ADDR."""
        request = self.rf.post("/account/login/", REMOTE_ADDR="127.0.0.1")
        self.assertEqual(get_client_ip(request), "127.0.0.1")

    def test_strips_whitespace_in_cf_ip(self) -> None:
        request = self.rf.post("/account/login/", HTTP_CF_CONNECTING_IP="  203.0.113.30  ")
        self.assertEqual(get_client_ip(request), "203.0.113.30")
