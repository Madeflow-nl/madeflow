"""Spec 31: readonly cadeaucontext voor de gewone ordermails.

Alleen de cadeaufeiten van de order; het doorgeefblok is sinds sep 2026 een
aparte doorgeefmail na het ophalen. Maakt niets aan.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone

from gifts.models import GiftGrant
from gifts.services.order_mail_context import build_gift_order_mail_context
from gifts.services.referral import give_gift
from orders.models import Order
from orders.tests_services_gift_checkout import GiftCheckoutBase

KEY = "44444444-4444-4444-8444-444444444444"


def gift_routes(tenant_pk: int, campaign_pk: int, classification: str) -> dict[str, Any]:
    route: dict[str, Any] = {
        "approval_reference": "local-test-only",
        "provider": "postmark",
        "sender_domain": "mail.example.com",
        "stream": "outbound" if classification == "transactional" else "gift-test",
        "classification": classification,
    }
    if classification == "broadcast":
        route["server_id"] = "123"
    return {f"{tenant_pk}:{campaign_pk}": route}


class GiftOrderMailBase(GiftCheckoutBase):
    """Cadeauorder van EUR 0 plus een transactionele vrijgave voor het blok."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.email_provider, self.tenant.sender_domain = "postmark", "mail.example.com"
        self.tenant.save()
        self.order, _token = self._create([], payment_method="", idempotency_key=KEY)
        self.use_routes("transactional")

    def use_routes(self, classification: str) -> None:
        routes = gift_routes(self.tenant.pk, self.grant.campaign_id, classification)
        self.enterContext(
            override_settings(
                GIFT_REFERRAL_ROUTES=routes,
                GIFT_SHARE_BLOCK_ROUTES=routes,
                POSTMARK_SERVER_TOKEN="local-test-only",
            )
        )

    def fresh_order(self) -> Order:
        return Order.objects.select_related("tenant").get(pk=self.order.pk)

    def give_away(self) -> None:
        from gifts.services.credentials import make_gift_token

        token = make_gift_token(self.tenant, self.grant.pk, purpose="share")
        with patch("gifts.services.referral.schedule_gift_mail"):
            give_gift(
                self.tenant,
                token,
                "noor@example.com",
                giver_name="Sam",
                first_name="Noor",
                send_requested=True,
            )


class GiftOrderMailContextTests(GiftOrderMailBase):
    def test_plain_order_gets_nothing(self) -> None:
        plain = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=self.order.total,
        )
        self.assertEqual(build_gift_order_mail_context(plain), {})

    def test_gift_facts_only_readonly_single_query_without_share_link(self) -> None:
        order = self.fresh_order()
        grants_before = GiftGrant.objects.count()
        with self.assertNumQueries(1):
            context = build_gift_order_mail_context(order)
        self.assertEqual(
            context,
            {
                "gift_order": True,
                "gift_line_id": order.lines.get().pk,
                "gift_product_name": self.grant.product.name,
            },
        )
        self.assertNotIn(self.grant.code, str(context))
        self.assertEqual(GiftGrant.objects.count(), grants_before)

    def test_other_tenant_order_id_gets_nothing(self) -> None:
        stranger = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="processing",
            order_date=timezone.now(),
            total=self.order.total,
        )
        self.assertEqual(build_gift_order_mail_context(stranger), {})
