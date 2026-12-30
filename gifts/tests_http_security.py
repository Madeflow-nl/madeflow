from __future__ import annotations

from datetime import timedelta

from django.test import RequestFactory, override_settings
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, Throttled

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from gifts.http_security import bind_public_campaign, client_key, enforce_gift_csrf, limit_mailbox
from gifts.models import GiftCampaign
from products.models import Product


class GiftHttpSecurityTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        product = Product.objects.create(tenant=self.tenant, name="Brood")
        self.campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            slug="gift",
            name="Cadeau",
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )
        self.host = self.tenant.get_shop_domain()
        self.origin = f"https://{self.host}"
        self.routes = {
            self.host: {
                "tenant_id": self.tenant.pk,
                "campaign_id": self.campaign.pk,
                "origins": [self.origin],
            }
        }
        self.factory = RequestFactory()

    def test_binding_requires_explicit_host_tenant_and_campaign(self) -> None:
        request = self.factory.get("/cadeau/", HTTP_HOST=self.host)
        request.tenant = self.tenant  # type: ignore[attr-defined]
        with override_settings(GIFT_PUBLIC_CAMPAIGNS=self.routes):
            self.assertEqual(bind_public_campaign(request).campaign.pk, self.campaign.pk)
            request.tenant = self.other_tenant  # type: ignore[attr-defined]
            with self.assertRaises(PermissionDenied):
                bind_public_campaign(request)
        request.tenant = self.tenant  # type: ignore[attr-defined]
        with self.assertRaises(PermissionDenied):
            bind_public_campaign(request)

    def test_missing_csrf_or_wrong_origin_is_rejected(self) -> None:
        request = self.factory.post(
            "/cadeau/", {}, secure=True, HTTP_HOST=self.host, HTTP_ORIGIN=self.origin
        )
        with self.assertRaises(PermissionDenied):
            enforce_gift_csrf(request, frozenset({self.origin}))
        request.META["HTTP_ORIGIN"] = "https://foreign.example"
        with self.assertRaises(PermissionDenied):
            enforce_gift_csrf(request, frozenset({self.origin}))

    def test_untrusted_forwarding_cannot_select_rate_limit_identity(self) -> None:
        request = self.factory.get(
            "/cadeau/", REMOTE_ADDR="192.0.2.1", HTTP_X_FORWARDED_FOR="203.0.113.9"
        )
        request.tenant = self.tenant  # type: ignore[attr-defined]
        self.assertIn("192.0.2.1", client_key("gift", request))
        request.META["HTTP_X_GIFT_CLIENT_IP"] = "203.0.113.9"
        with self.assertRaises(PermissionDenied):
            client_key("gift", request)

    @override_settings(GIFT_TRUSTED_PROXY_NETWORKS=["192.0.2.0/24"])
    def test_trusted_proxy_keeps_two_visitors_separate(self) -> None:
        keys = []
        for address in ("203.0.113.1", "203.0.113.2"):
            request = self.factory.get(
                "/cadeau/", REMOTE_ADDR="192.0.2.1", HTTP_X_GIFT_CLIENT_IP=address
            )
            request.tenant = self.tenant  # type: ignore[attr-defined]
            keys.append(client_key("gift", request))
        self.assertNotEqual(*keys)

    def test_mailbox_limit_is_tenant_bound_and_case_insensitive(self) -> None:
        for _ in range(3):
            limit_mailbox(self.tenant, "signup", "Anne@example.com")
        with self.assertRaises(Throttled):
            limit_mailbox(self.tenant, "signup", " ANNE@example.com ")
        limit_mailbox(self.other_tenant, "signup", "anne@example.com")
