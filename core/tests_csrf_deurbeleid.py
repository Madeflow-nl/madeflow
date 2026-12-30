"""Zware security-tests voor het eigen deurbeleid (COMMIT_5).

Twee lagen:
- VerifiedHostCsrfMiddleware: same-origin CSRF-pass alleen voor vertrouwde hosts;
- TenantRoutingMiddleware: onbekende host -> 404 (het host-toelatings-deurbeleid),
  ook nu ALLOWED_HOSTS=["*"] Django's eigen slot uitzet.
"""

from __future__ import annotations

from django.http import HttpResponse
from django.middleware.csrf import RejectRequest
from django.test import RequestFactory, TestCase, override_settings

from core.middleware import TenantRoutingMiddleware
from core.middleware_csrf import VerifiedHostCsrfMiddleware
from core.models import Tenant
from core.services.host_trust import invalidate_verified_hosts_cache


@override_settings(ALLOWED_HOSTS=["*"], STATIC_ALLOWED_HOSTS=["testserver", ".madeflow.nl"])
class VerifiedHostCsrfOriginTests(TestCase):
    """`_origin_verified`: de same-origin auto-pass mag alleen voor vertrouwde hosts."""

    def setUp(self) -> None:
        invalidate_verified_hosts_cache()
        self.addCleanup(invalidate_verified_hosts_cache)
        self.mw = VerifiedHostCsrfMiddleware(lambda r: HttpResponse())
        self.rf = RequestFactory()

    def _origin_ok(self, host: str, origin: str) -> bool:
        request = self.rf.post("/", secure=True, SERVER_NAME=host, HTTP_ORIGIN=origin)
        return self.mw._origin_verified(request)

    def test_verified_host_same_origin_passes(self) -> None:
        Tenant.objects.create(name="aar", slug="aar", domain="goudenaar.nl", domain_verified=True)
        invalidate_verified_hosts_cache()
        self.assertTrue(self._origin_ok("goudenaar.nl", "https://goudenaar.nl"))

    def test_static_madeflow_host_same_origin_passes(self) -> None:
        self.assertTrue(
            self._origin_ok("korenschoof.madeflow.nl", "https://korenschoof.madeflow.nl")
        )

    def test_unverified_host_same_origin_rejected(self) -> None:
        Tenant.objects.create(name="aar", slug="aar", domain="goudenaar.nl", domain_verified=False)
        invalidate_verified_hosts_cache()
        # Same-origin POST op een routerend maar ONBEVESTIGD domein -> geen CSRF-trust.
        self.assertFalse(self._origin_ok("goudenaar.nl", "https://goudenaar.nl"))

    def test_host_header_injection_rejected(self) -> None:
        # Volledig onbekende host die zichzelf als Origin opgeeft -> geen trust.
        self.assertFalse(self._origin_ok("evil.com", "https://evil.com"))

    def test_cross_origin_rejected(self) -> None:
        Tenant.objects.create(name="aar", slug="aar", domain="goudenaar.nl", domain_verified=True)
        invalidate_verified_hosts_cache()
        # Andere Origin dan de host -> valt op Django's expliciete trusted-origins (leeg).
        self.assertFalse(self._origin_ok("goudenaar.nl", "https://evil.com"))


@override_settings(ALLOWED_HOSTS=["*"], STATIC_ALLOWED_HOSTS=["testserver", ".madeflow.nl"])
class VerifiedHostCsrfRefererTests(TestCase):
    """`_check_referer`: de get_host()-fallback mag alleen voor vertrouwde hosts."""

    def setUp(self) -> None:
        invalidate_verified_hosts_cache()
        self.addCleanup(invalidate_verified_hosts_cache)
        self.mw = VerifiedHostCsrfMiddleware(lambda r: HttpResponse())
        self.rf = RequestFactory()

    def _check(self, host: str, referer: str) -> None:
        request = self.rf.post("/", secure=True, SERVER_NAME=host, HTTP_REFERER=referer)
        self.mw._check_referer(request)

    def test_trusted_host_referer_matches_host(self) -> None:
        # *.madeflow.nl is statisch vertrouwd -> host-fallback mag, geen raise.
        self._check("korenschoof.madeflow.nl", "https://korenschoof.madeflow.nl/x")

    def test_untrusted_host_referer_fallback_rejected(self) -> None:
        Tenant.objects.create(name="aar", slug="aar", domain="goudenaar.nl", domain_verified=False)
        invalidate_verified_hosts_cache()
        # Onbevestigde host: de get_host()-referer-fallback mag NIET redden.
        with self.assertRaises(RejectRequest):
            self._check("goudenaar.nl", "https://goudenaar.nl/x")


class UnknownHostRoutingTests(TestCase):
    """TenantRoutingMiddleware blijft het host-deurbeleid: onbekende host -> 404."""

    def setUp(self) -> None:
        TenantRoutingMiddleware.invalidate_cache()
        self.addCleanup(TenantRoutingMiddleware.invalidate_cache)

    @override_settings(ALLOWED_HOSTS=["*"])
    def test_unknown_host_returns_404(self) -> None:
        # Minstens 1 tenant met een domein -> _has_custom_domains -> onbekend = 404.
        Tenant.objects.create(name="aar", slug="aar", domain="goudenaar.nl", domain_verified=True)
        TenantRoutingMiddleware.invalidate_cache()
        response = self.client.get("/", HTTP_HOST="totally-unknown-evil.com")
        self.assertEqual(response.status_code, 404)
