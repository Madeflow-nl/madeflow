"""Django-kant van de private cadeaugateway (spec 41) via de volledige middleware.

Simuleert wat de Caddy-gateway doorgeeft: REMOTE_ADDR uit het interne subnet, een
vaste webshophost en ``X-Gift-Client-IP``. De Caddy-kant zelf bewaakt
``tests/test_gift_gateway_config.py``; de runtimeproef staat in de feature-doc.
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.cache import cache
from django.test import Client, SimpleTestCase, override_settings
from django.utils import timezone

from branding.models import BrandKit
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from gifts.config import json_mapping_env, trusted_proxy_networks_env
from gifts.models import GiftCampaign, GiftGrant
from products.models import Product

GATEWAY_PEER = "10.241.41.3"
WEBSITE_ORIGIN = "https://www.korenschoof.example"


class GiftGatewayHttpTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        BrandKit.load(self.tenant)
        product = Product.objects.create(tenant=self.tenant, name="Cadeaubrood")
        self.campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            slug="gift",
            name="Cadeau",
            is_active=True,
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )
        self.host = self.tenant.get_shop_domain()
        self.enterContext(
            override_settings(
                GIFT_PUBLIC_CAMPAIGNS={
                    self.host: {
                        "tenant_id": self.tenant.pk,
                        "campaign_id": self.campaign.pk,
                        "origins": [WEBSITE_ORIGIN],
                    }
                },
                GIFT_TRUSTED_PROXY_NETWORKS=("10.241.41.0/29",),
                RATELIMIT_ENABLE=True,
            )
        )

    def gateway(self, visitor: str, *, host: str | None = None) -> Client:
        return Client(
            enforce_csrf_checks=True,
            HTTP_HOST=host or self.host,
            HTTP_ORIGIN=WEBSITE_ORIGIN,
            HTTP_X_GIFT_CLIENT_IP=visitor,
            REMOTE_ADDR=GATEWAY_PEER,
        )

    def test_two_visitors_get_the_host_tenant_and_separate_limits(self) -> None:
        first, second = self.gateway("203.0.113.1"), self.gateway("203.0.113.2")
        response = first.get("/cadeau/config/", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["product"], "Cadeaubrood")
        self.assertIn("no-store", response["Cache-Control"])
        for _ in range(59):
            first.get("/cadeau/config/", secure=True)
        self.assertEqual(first.get("/cadeau/config/", secure=True).status_code, 403)
        self.assertEqual(second.get("/cadeau/config/", secure=True).status_code, 200)

    def test_signup_through_gateway_binds_to_the_fixed_tenant(self) -> None:
        browser = self.gateway("203.0.113.7")
        token = browser.get("/cadeau/csrf/", secure=True).json()["csrf_token"]
        response = browser.post(
            "/cadeau/aanmelden/",
            {"email": "anne@example.com", "newsletter_requested": True},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(GiftGrant.objects.get().tenant_id, self.tenant.pk)

    def test_wrong_origin_or_missing_csrf_is_refused(self) -> None:
        browser = self.gateway("203.0.113.8")
        token = browser.get("/cadeau/csrf/", secure=True).json()["csrf_token"]
        response = browser.post(
            "/cadeau/aanmelden/",
            {"email": "anne@example.com", "newsletter_requested": True},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
            HTTP_ORIGIN="https://evil.example",
            secure=True,
        )
        self.assertEqual(response.status_code, 403)
        response = browser.post(
            "/cadeau/aanmelden/",
            {"email": "anne@example.com", "newsletter_requested": True},
            content_type="application/json",
            secure=True,
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(GiftGrant.objects.exists())

    def test_other_tenant_host_or_disabled_host_gets_no_campaign(self) -> None:
        other = self.gateway("203.0.113.9", host=self.other_tenant.get_shop_domain())
        self.assertEqual(other.get("/cadeau/config/", secure=True).status_code, 403)
        disabled = self.gateway("203.0.113.9", host="gift-gateway-disabled.invalid")
        self.assertNotEqual(disabled.get("/cadeau/config/", secure=True).status_code, 200)

    def test_public_ingress_cannot_choose_the_rate_limit_identity(self) -> None:
        spoofing = Client(
            HTTP_HOST=self.host, HTTP_X_GIFT_CLIENT_IP="203.0.113.1", REMOTE_ADDR="172.18.0.5"
        )
        self.assertEqual(spoofing.get("/cadeau/config/", secure=True).status_code, 403)
        spoofing = Client(
            HTTP_HOST=self.host, HTTP_X_GIFT_CLIENT_IP="not-an-ip", REMOTE_ADDR=GATEWAY_PEER
        )
        self.assertEqual(spoofing.get("/cadeau/config/", secure=True).status_code, 403)


class GiftGatewayEnvConfigTests(SimpleTestCase):
    def test_json_mapping_env_is_empty_on_missing_or_invalid_values(self) -> None:
        with patch("sys.stderr", new_callable=StringIO) as stderr:
            self.assertEqual(json_mapping_env("X", None), {})
            self.assertEqual(json_mapping_env("X", "{kapot"), {})
            self.assertEqual(json_mapping_env("X", "[1]"), {})
        self.assertIn("STARTUP WARNING", stderr.getvalue())
        self.assertEqual(json_mapping_env("X", '{"a": {"tenant_id": 1}}'), {"a": {"tenant_id": 1}})

    def test_trusted_proxy_networks_env_only_accepts_small_private_networks(self) -> None:
        self.assertEqual(
            trusted_proxy_networks_env("X", "10.241.41.0/29, 10.241.42.0/29"),
            ("10.241.41.0/29", "10.241.42.0/29"),
        )
        with patch("sys.stderr", new_callable=StringIO):
            for raw in ("0.0.0.0/0", "10.0.0.0/8", "93.184.216.0/29", "10.241.41.1/29", "kapot"):
                with self.subTest(raw=raw):
                    self.assertEqual(trusted_proxy_networks_env("X", raw), ())
        self.assertEqual(trusted_proxy_networks_env("X", ""), ())
