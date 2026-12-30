"""Spec 46: de hele uitgifteketen over echte ingangen, twee tenants, drie mailboxen.

Sam meldt zich aan, bestelt met de knop uit zijn cadeaumail, haalt op, krijgt twee
dagen later de doorgeefmail en geeft door aan Anne. Anne typt haar code, bestelt,
haalt op en geeft door aan Noor. Codes en tokens komen uit de verstuurde mails
(lokale capture via de echte queue, eager), niet uit de database. Tijd is gefixeerd
en schuift expliciet. Geen provider, geen netwerk.

De races (dubbele aanmelding, laatste plek, doorgeven, verzilveren) staan in
``gifts.tests_campaign_concurrency`` op PostgreSQL.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch
from urllib.parse import unquote, urlencode
from uuid import uuid4

import fakeredis
from django.core import mail
from django.core.mail import EmailMessage
from django.core.management import call_command
from django.test import Client, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from branding.models import BrandKit
from core.models import Tenant
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import NewsletterConsent
from gifts.models import GiftCampaign, GiftGrant
from gifts.tests_services_order_mail_context import gift_routes
from orders.models import Order, PickupLocation
from orders.services.order_settlement import CHOICE_CASH, needs_settlement, settle
from orders.services.order_status import OrderStatusService
from payments.models import Payment
from products.models import Product, ProductPrice

ORDER_LINK = re.compile(r"/bestellen/start/#cadeau=([^&\s\"<]+)(?:&(?:amp;)?bevestig=([^\s\"<]+))?")
SHARE_LINK = re.compile(r"/cadeau/doorgeven/([^/\s\"<]+)/")
CONFIRM_LINK = re.compile(r"/cadeau/aangemeld/#bevestig=([^\s\"<]+)")
CONFIRM_SUBJECT = "Bevestig je aanmelding bij "


@contextmanager
def at(moment: datetime) -> Iterator[None]:
    """Zet de bevroren klok (``now`` en ``localdate``) op een ander vast moment."""
    aware = timezone.make_aware(moment)
    with (
        patch("django.utils.timezone.now", return_value=aware),
        patch("django.utils.timezone.localdate", return_value=aware.date()),
    ):
        yield


@override_settings(CELERY_TASK_ALWAYS_EAGER=True, CELERY_TASK_EAGER_PROPAGATES=True)
@patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class GiftJourneyBase(FrozenTimeMixin, TwoTenantTestCase):
    """Campagne aan, vrijgaven open, mails lopen door de echte queue naar locmem."""

    # FIXED_NOW: woensdag 6 mei 2026 12:00; ophalen op vrijdag 8 mei.

    def setUp(self) -> None:
        super().setUp()
        self.enterContext(
            patch("notifications.email_queue.tasks.get_redis", return_value=fakeredis.FakeRedis())
        )
        self.enterContext(
            patch("notifications.email_queue.tasks.acquire_rate_token", return_value=(True, 0.0))
        )
        self.campaign = self.make_campaign(self.tenant, self.vat_laag, self.price_category)
        self.other_campaign = self.make_campaign(
            self.other_tenant, self.other_vat_laag, self.other_price_category
        )
        self.price_category.allowed_payment_methods = ["mollie", "cod"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        self.extra = Product.objects.create(
            tenant=self.tenant, name="Krentenbol", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.extra, category=self.price_category, price=Decimal("1.00")
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True
        )
        self.other_location = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Andere winkel", is_active=True
        )
        self.pickup_date = timezone.localdate() + timedelta(days=2)
        public: dict[str, Any] = {}
        routes: dict[str, Any] = {}
        for tenant, campaign in (
            (self.tenant, self.campaign),
            (self.other_tenant, self.other_campaign),
        ):
            host = tenant.get_shop_domain()
            public[host] = {
                "tenant_id": tenant.pk,
                "campaign_id": campaign.pk,
                "origins": [f"https://{host}"],
            }
            routes.update(gift_routes(tenant.pk, campaign.pk, "transactional"))
        self.enterContext(
            override_settings(
                GIFT_PUBLIC_CAMPAIGNS=public,
                GIFT_REFERRAL_ROUTES=routes,
                GIFT_SHARE_BLOCK_ROUTES=routes,
                POSTMARK_SERVER_TOKEN="local-test-only",
            )
        )

    def make_campaign(self, tenant: Tenant, vat: Any, category: Any) -> GiftCampaign:
        BrandKit.load(tenant)
        tenant.email_provider, tenant.sender_domain = "postmark", "mail.example.com"
        tenant.save()
        product = Product.objects.create(
            tenant=tenant,
            name="Broodje als cadeautje",
            vat_category=vat,
            is_active=True,
            hide_from_webshop=True,
        )
        ProductPrice.objects.create(product=product, category=category, price=Decimal("3.00"))
        return GiftCampaign.objects.create(
            tenant=tenant,
            product=product,
            slug="cadeau",
            name="Een broodje als cadeautje",
            is_active=True,
            issuance_limit=100,
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=365),
        )

    # --- Bezoeker en klant -------------------------------------------------------

    def browser(self, tenant: Tenant | None = None) -> Client:
        host = (tenant or self.tenant).get_shop_domain()
        client = Client(enforce_csrf_checks=True, HTTP_HOST=host, HTTP_ORIGIN=f"https://{host}")
        client.get("/cadeau/csrf/", secure=True)
        return client

    def signup(
        self,
        email: str,
        first_name: str = "",
        tenant: Tenant | None = None,
        *,
        confirm: bool = True,
    ) -> Any:
        """Aanmelden; standaard daarna ook de klik in de nieuwe bevestigmail."""
        client = self.browser(tenant)
        with self.captureOnCommitCallbacks(execute=True):
            response = client.post(
                "/cadeau/aanmelden/",
                {"email": email, "first_name": first_name, "newsletter_requested": True},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
                secure=True,
            )
        subject = CONFIRM_SUBJECT + (tenant or self.tenant).name
        fresh = [m for m in self.mails_to(email.lower()) if m.subject == subject]
        if confirm and fresh:
            self.assertEqual(
                self.click_confirm(self.confirm_token(fresh[-1]), tenant).status_code, 204
            )
        return response

    def click_confirm(self, confirm_token: str, tenant: Tenant | None = None) -> Any:
        """Wat de bedankpagina (of de oude bestelknop) doet: één POST uit de browser."""
        client = self.browser(tenant)
        client.get("/cadeau/bevestig/", secure=True)
        with self.captureOnCommitCallbacks(execute=True):
            return client.post(
                "/cadeau/bevestig/",
                {"token": confirm_token},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
                secure=True,
            )

    def place_order(
        self,
        email: str,
        tenant: Tenant | None = None,
        key: str | None = None,
        **fields: Any,
    ) -> Any:
        tenant = tenant or self.tenant
        location = self.location if tenant == self.tenant else self.other_location
        payload: dict[str, Any] = {
            "customer_name": email.split("@")[0].title(),
            "customer_email": email,
            "customer_phone": "0612345678",
            "lines": [],
            "fulfilment_type": "pickup",
            "pickup_date": self.pickup_date.isoformat(),
            "pickup_location_id": location.pk,
            "idempotency_key": key or str(uuid4()),
            **fields,
        }
        api = APIClient(HTTP_HOST=tenant.get_shop_domain())
        with self.captureOnCommitCallbacks(execute=True):
            return api.post("/api/orders/", payload, format="json", secure=True)

    def share(self, share_token: str, email: str, first_name: str, giver_name: str) -> Any:
        client = self.browser()
        client.get(f"/cadeau/doorgeven/{share_token}/", secure=True)
        payload = {
            "email": email,
            "first_name": first_name,
            "giver_name": giver_name,
            "send_requested": "true",
            "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        }
        with self.captureOnCommitCallbacks(execute=True):
            return client.post(
                f"/cadeau/doorgeven/{share_token}/",
                urlencode(payload),
                content_type="application/x-www-form-urlencoded",
                secure=True,
            )

    # --- Bakkerij en cron ------------------------------------------------------

    def pick_up(self, order_id: int) -> None:
        """Bakkerij zet de order op klaar en daarna op opgehaald."""
        for status in ("ready_pickup", "completed"):
            order = Order.objects.select_related("tenant", "customer").get(pk=order_id)
            if status == "completed" and needs_settlement(order):
                settle(order, CHOICE_CASH, actor=None)  # afrekenen bij afhalen: contant
            with self.captureOnCommitCallbacks(execute=True):
                OrderStatusService().transition(order, status)

    def run_crons(self, *names: str) -> None:
        for name in names or ("send_baking_reminders", "send_review_requests"):
            with self.captureOnCommitCallbacks(execute=True):
                call_command(name, stdout=_Sink())

    # --- Mailbox ---------------------------------------------------------------

    def mails_to(self, address: str) -> list[EmailMessage]:
        return [message for message in mail.outbox if address in message.to]

    def gift_mails_to(self, address: str) -> list[EmailMessage]:
        """Alleen de cadeaumails met code, zonder de bevestigmail ervoor."""
        return [m for m in self.mails_to(address) if not m.subject.startswith(CONFIRM_SUBJECT)]

    def confirm_token(self, message: EmailMessage) -> str:
        found = CONFIRM_LINK.search(str(message.body))
        assert found is not None, message.body
        return unquote(found.group(1))

    def order_tokens(self, message: EmailMessage) -> tuple[str, str]:
        found = ORDER_LINK.search(str(message.body))
        assert found is not None, message.body
        return unquote(found.group(1)), unquote(found.group(2) or "")

    def share_token(self, message: EmailMessage) -> str:
        found = SHARE_LINK.search(str(message.body))
        assert found is not None, message.body
        return unquote(found.group(1))

    def code_in(self, message: EmailMessage) -> str:
        """De code staat leesbaar in de mail (``<PREFIX>-XXXX-XXXX``)."""
        found = re.search(r"\b[A-Z0-9]{2,}-[A-Z0-9]{4}-[A-Z0-9]{4}\b", str(message.body))
        assert found is not None, message.body
        return found.group(0)


class _Sink:
    def write(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def flush(self) -> None:
        return None


class GiftIssuanceJourneyTests(GiftJourneyBase):
    def test_sam_anne_noor_chain_with_own_bread_and_own_ninety_days(self, *_mocks: Any) -> None:
        # Aanmelden; een dubbele submit maakt geen tweede recht en geen tweede mail.
        for _ in range(2):
            self.assertEqual(self.signup("Sam@Example.com", "Sam", confirm=False).status_code, 200)
        sam = GiftGrant.objects.get(tenant=self.tenant, email="sam@example.com")
        self.assertEqual(sam.expires_at, sam.issued_at + timedelta(days=90))
        # Eerst alleen de bevestigmail, zonder code; de aanvraag blijft pending.
        (confirm_mail,) = self.mails_to("sam@example.com")
        self.assertTrue(confirm_mail.subject.startswith(CONFIRM_SUBJECT))
        self.assertNotIn(sam.code, confirm_mail.body)
        self.assertEqual(
            NewsletterConsent.objects.get(tenant=self.tenant, email=sam.email).status, "pending"
        )

        # Bevestigen gebeurt pas bij de POST uit de browser; dan volgt de cadeaumail.
        confirm_token = self.confirm_token(confirm_mail)
        self.assertEqual(self.click_confirm(confirm_token).status_code, 204)
        self.assertEqual(self.click_confirm(confirm_token).status_code, 204)
        self.assertEqual(
            NewsletterConsent.objects.get(tenant=self.tenant, email=sam.email).status, "confirmed"
        )
        (gift_mail,) = self.gift_mails_to("sam@example.com")
        checkout_token = self.order_tokens(gift_mail)[0]
        self.assertIn(self.code_in(gift_mail), gift_mail.body)

        # Bestellen met de knop uit de mail: EUR 0, geen betaling, recht gebonden.
        response = self.place_order("sam@example.com", gift_token=checkout_token)
        self.assertEqual(response.status_code, 201, response.content)
        sam_order = Order.objects.get(pk=response.json()["order_id"])
        self.assertEqual(sam_order.total, Decimal("0.00"))
        self.assertFalse(Payment.objects.filter(order=sam_order).exists())
        sam.refresh_from_db()
        self.assertEqual(sam.order_id, sam_order.pk)

        # Ophalen op vrijdag; zondag 10:05 draait de doorgeefcron.
        with at(datetime(2026, 5, 8, 16, 0)):
            self.pick_up(sam_order.pk)
        with at(datetime(2026, 5, 10, 10, 5)):
            self.run_crons("send_gift_forward_mails")
            forward = self.mails_to("sam@example.com")[-1]
            self.assertEqual(forward.subject, "Een klein gebaar kan verder rijzen")
            sam_share = self.share_token(forward)
            grants_before = GiftGrant.objects.count()
            # Lezen van de doorgeefpagina muteert niets.
            self.assertEqual(
                self.browser().get(f"/cadeau/doorgeven/{sam_share}/", secure=True).status_code,
                200,
            )
            self.assertEqual(GiftGrant.objects.count(), grants_before)
            self.assertEqual(
                self.share(sam_share, "anne@example.com", "Anne", "Sam").status_code, 200
            )
            # Een tweede doorgave, of via de andere tenant, levert niets op.
            self.assertEqual(self.share(sam_share, "bo@example.com", "Bo", "Sam").status_code, 400)
            other = Client(HTTP_HOST=self.other_tenant.get_shop_domain())
            self.assertEqual(
                other.get(f"/cadeau/doorgeven/{sam_share}/", secure=True).status_code, 404
            )

        anne = GiftGrant.objects.get(tenant=self.tenant, email="anne@example.com")
        self.assertEqual(anne.referred_by_id, sam.pk)
        self.assertEqual(anne.issued_at, timezone.make_aware(datetime(2026, 5, 10, 10, 5)))
        self.assertEqual(anne.expires_at, anne.issued_at + timedelta(days=90))
        self.assertFalse(GiftGrant.objects.filter(email="bo@example.com").exists())
        self.assertFalse(NewsletterConsent.objects.filter(email="anne@example.com").exists())
        sam_after = GiftGrant.objects.get(pk=sam.pk)
        self.assertEqual((sam_after.expires_at, sam_after.order_id), (sam.expires_at, sam_order.pk))

        # Anne: cadeaumail zonder bevestigtoken; zij typt de code en neemt een betaalde extra.
        (anne_mail,) = self.mails_to("anne@example.com")
        self.assertEqual(self.order_tokens(anne_mail)[1], "")
        anne_code = self.code_in(anne_mail)
        self.assertEqual(
            self.place_order(
                "anne@example.com", tenant=self.other_tenant, gift_code=anne_code
            ).status_code,
            400,
        )
        with at(datetime(2026, 5, 10, 11, 0)):
            self.pickup_date = timezone.localdate() + timedelta(days=2)
            response = self.place_order(
                "anne@example.com",
                gift_code=anne_code.lower(),
                lines=[{"product_id": self.extra.pk, "quantity": 1}],
                payment_method="cod",
            )
        self.assertEqual(response.status_code, 201, response.content)
        anne_order = Order.objects.get(pk=response.json()["order_id"])
        gift_line = anne_order.lines.get(product=self.campaign.product)
        self.assertEqual((gift_line.quantity, gift_line.total_price), (1, Decimal("0.00")))
        extra_line = anne_order.lines.get(product=self.extra)
        self.assertEqual(anne_order.total, extra_line.total_price + (extra_line.total_tax or 0))
        self.assertFalse(Order.objects.filter(tenant=self.other_tenant).exists())

        with at(datetime(2026, 5, 12, 16, 0)):
            self.pick_up(anne_order.pk)
        with at(datetime(2026, 5, 14, 10, 5)):
            self.run_crons("send_gift_forward_mails")
            anne_share = self.share_token(self.mails_to("anne@example.com")[-1])
            self.assertEqual(
                self.share(anne_share, "noor@example.com", "Noor", "Anne").status_code, 200
            )
        noor = GiftGrant.objects.get(tenant=self.tenant, email="noor@example.com")
        self.assertEqual(noor.referred_by_id, anne.pk)
        self.assertEqual(noor.expires_at, noor.issued_at + timedelta(days=90))
        self.assertGreater(noor.expires_at, anne.expires_at)
        self.assertEqual(len(self.mails_to("noor@example.com")), 1)
        self.assertEqual(GiftGrant.objects.filter(tenant=self.tenant).count(), 3)
        self.assertFalse(GiftGrant.objects.filter(tenant=self.other_tenant).exists())

    def test_other_tenant_runs_its_own_campaign_with_the_same_address(self, *_mocks: Any) -> None:
        self.signup("sam@example.com")
        self.signup("sam@example.com", tenant=self.other_tenant)
        own = GiftGrant.objects.get(tenant=self.tenant)
        foreign = GiftGrant.objects.get(tenant=self.other_tenant)
        self.assertNotEqual(own.code, foreign.code)
        own_mail, foreign_mail = self.gift_mails_to("sam@example.com")
        own_code = self.code_in(own_mail)
        foreign_token = self.order_tokens(foreign_mail)[0]
        # Het token van de andere bakkerij opent hier niets; de eigen code wel.
        refused = self.place_order("sam@example.com", gift_token=foreign_token)
        self.assertEqual(refused.status_code, 400, refused.content)
        placed = self.place_order("sam@example.com", gift_code=own_code)
        self.assertEqual(placed.status_code, 201, placed.content)
        self.assertIsNone(GiftGrant.objects.get(pk=foreign.pk).order_id)

    def test_pause_stops_new_issuance_but_honours_issued_codes(self, *_mocks: Any) -> None:
        self.signup("sam@example.com")
        token = self.order_tokens(self.gift_mails_to("sam@example.com")[0])[0]
        GiftCampaign.objects.filter(pk=self.campaign.pk).update(is_active=False)
        # Neutraal antwoord (geen adreslookup), maar geen recht en geen mail.
        self.assertEqual(self.signup("anne@example.com").status_code, 200)
        self.assertFalse(GiftGrant.objects.filter(email="anne@example.com").exists())
        self.assertEqual(self.mails_to("anne@example.com"), [])
        response = self.place_order("sam@example.com", gift_token=token)
        self.assertEqual(response.status_code, 201, response.content)
        GiftCampaign.objects.filter(pk=self.campaign.pk).update(is_active=True)
        self.signup("anne@example.com")
        self.assertEqual(len(self.gift_mails_to("anne@example.com")), 1)

    def test_expired_code_is_refused_and_a_failed_order_keeps_it(self, *_mocks: Any) -> None:
        self.signup("sam@example.com")
        token = self.order_tokens(self.gift_mails_to("sam@example.com")[0])[0]
        with patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=False):
            self.assertEqual(self.place_order("sam@example.com", gift_token=token).status_code, 400)
        self.assertIsNone(GiftGrant.objects.get(email="sam@example.com").order_id)
        with at(datetime(2026, 8, 5, 12, 0)):
            self.pickup_date = timezone.localdate() + timedelta(days=2)
            refused = self.place_order("sam@example.com", gift_token=token)
        self.assertEqual(refused.status_code, 400)
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())
