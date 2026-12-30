"""Tests voor RATELIMIT_IP_META_KEY (bakery_backoffice/settings/base.py).

REDTEAM_2026-08-19 R5: zonder deze setting leest django-ratelimit REMOTE_ADDR,
en achter Cloudflare -> Caddy -> gunicorn is dat altijd het Docker-IP van Caddy.
Alle ~38 `@ratelimit(key="ip")`-decorators deelden daardoor een platform-brede
emmer i.p.v. een emmer per aanvaller. De fix hergebruikt dezelfde
`accounts.axes_helpers.get_client_ip`-callable als axes.

Deze tests bewijzen (a) dat django-ratelimit de callable via de dotted-path
setting daadwerkelijk aanroept en het CF-Connecting-IP/REMOTE_ADDR-gedrag
overneemt, en (b) dat twee "aanvallers" met verschillende CF-Connecting-IP nu
aparte buckets krijgen op een echte, publieke `@ratelimit(key="ip")`-view.
"""

from __future__ import annotations

from django.core.cache import cache
from django.test import RequestFactory, TestCase, override_settings
from django_ratelimit.core import _get_ip
from rest_framework.test import APIClient

from core.models import Tenant


class RatelimitIpMetaKeySettingTest(TestCase):
    """Unit-niveau: de dotted-path setting resolveert naar get_client_ip."""

    def setUp(self) -> None:
        self.rf = RequestFactory()

    def test_prefers_cf_connecting_ip(self) -> None:
        request = self.rf.post(
            "/",
            HTTP_CF_CONNECTING_IP="203.0.113.30",
            HTTP_X_FORWARDED_FOR="9.9.9.9, 8.8.8.8",
            REMOTE_ADDR="172.18.0.6",
        )
        self.assertEqual(_get_ip(request), "203.0.113.30")

    def test_ignores_spoofed_x_forwarded_for(self) -> None:
        """Fail-closed: zonder CF-header telt X-Forwarded-For niet mee."""
        request = self.rf.post(
            "/",
            HTTP_X_FORWARDED_FOR="1.2.3.4, 9.9.9.9",
            REMOTE_ADDR="172.18.0.6",
        )
        self.assertEqual(_get_ip(request), "172.18.0.6")

    def test_falls_back_to_remote_addr_without_cf_header(self) -> None:
        """Feature-server/dev zonder Cloudflare-tunnel: gewoon REMOTE_ADDR."""
        request = self.rf.post("/", REMOTE_ADDR="127.0.0.1")
        self.assertEqual(_get_ip(request), "127.0.0.1")


@override_settings(RATELIMIT_ENABLE=True)
class RatelimitSeparateBucketsPerCfIpTest(TestCase):
    """Integratie: twee clients met verschillende CF-Connecting-IP delen geen bucket.

    `ProductListView` (`/api/products/`, `api/views/webshop_catalog.py`) is
    `@ratelimit(key="ip", rate="30/m", method="GET", block=True)`, AllowAny en
    tenant-gescoped op de singleton-tenant (pk=1), dezelfde view als de
    bestaande `api/tests/test_webshop_catalog_ratelimit.py`. Zonder de R5-fix
    delen beide clients de REMOTE_ADDR-bucket (Caddy-IP in productie); met de
    fix krijgt elk CF-Connecting-IP een eigen bucket.
    """

    url = "/api/products/"

    def setUp(self) -> None:
        cache.clear()
        Tenant.objects.get(pk=1)  # borgt dat de singleton-fixture bestaat

    def _get(self, client: APIClient, cf_ip: str) -> int:
        response = client.get(self.url, HTTP_CF_CONNECTING_IP=cf_ip)
        return int(response.status_code)

    def test_one_ip_exhausting_its_bucket_does_not_block_another_ip(self) -> None:
        attacker = APIClient()
        victim = APIClient()

        # Attacker (IP A) verbruikt zijn eigen 30/min-budget.
        statuses = [self._get(attacker, "1.1.1.1") for _ in range(30)]
        self.assertTrue(all(s == 200 for s in statuses), statuses)
        # 31e poging op hetzelfde IP wordt geblokkeerd (403 via block=True).
        self.assertEqual(self._get(attacker, "1.1.1.1"), 403)

        # Victim (IP B, andere CF-Connecting-IP) krijgt gewoon 200: aparte emmer.
        self.assertEqual(self._get(victim, "2.2.2.2"), 200)
