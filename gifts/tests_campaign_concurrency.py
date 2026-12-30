"""Spec 46: gelijktijdigheid over de echte HTTP-ingangen, op PostgreSQL.

Elke poging draait in een eigen thread met een eigen databaseverbinding en start
tegelijk (barrier). Mails lopen door de echte queue (eager) naar locmem, zodat
"geen tweede mail" gemeten wordt, niet aangenomen. De service-races per bouwsteen
staan in ``tests_services_*_concurrency``; hier gaat het om de hele ingang:
serializer, CSRF/origin, service, mailplanning en checkout samen.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from typing import TYPE_CHECKING, Any, TypeVar
from unittest import skipUnless
from unittest.mock import MagicMock, patch
from urllib.parse import urlencode
from uuid import uuid4

import fakeredis
from django.core import mail
from django.db import IntegrityError, connection, connections
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant
from core.test_base import FrozenTimeMixin
from customers.models import NewsletterConsent
from gifts.models import GiftCampaign, GiftDelivery, GiftGrant
from gifts.services.credentials import make_gift_token
from gifts.tests_services_order_mail_context import gift_routes
from orders.models import Order, PickupLocation
from orders.services.order_create import create_order
from payments.models import Payment
from products.models import PriceCategory, Product, ProductPrice, VatCategory

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse

_Result = TypeVar("_Result")

HOST = "cadeaurace.test"


@skipUnless(connection.vendor == "postgresql", "Echte rijlocks vereisen PostgreSQL")
@override_settings(
    ALLOWED_HOSTS=["*"],
    CELERY_TASK_ALWAYS_EAGER=True,
    CELERY_TASK_EAGER_PROPAGATES=True,
    RATELIMIT_ENABLE=False,
)
class GiftCampaignConcurrencyTests(FrozenTimeMixin, TransactionTestCase):
    # Bewust schone DB: fixtures moeten gecommit zichtbaar zijn voor andere verbindingen.

    def setUp(self) -> None:
        super().setUp()
        self.tenant = Tenant.objects.create(
            name="Cadeaurace",
            slug="cadeaurace",
            domain=HOST,
            domain_verified=True,
            email_provider="postmark",
            sender_domain="mail.example.com",
        )
        BrandKit.load(self.tenant)
        vat = VatCategory.objects.create(
            tenant=self.tenant, slug="laag", name="Laag", rate=Decimal("0.09")
        )
        category = PriceCategory.objects.create(
            tenant=self.tenant, slug="retail", name="Retail", display_incl_vat=True, is_default=True
        )
        product = Product.objects.create(
            tenant=self.tenant,
            name="Broodje als cadeautje",
            vat_category=vat,
            is_active=True,
            hide_from_webshop=True,
        )
        ProductPrice.objects.create(product=product, category=category, price=Decimal("3.00"))
        self.campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            slug="cadeau",
            name="Een broodje als cadeautje",
            is_active=True,
            issuance_limit=100,
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=365),
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True
        )
        routes = gift_routes(self.tenant.pk, self.campaign.pk, "transactional")
        public = {
            HOST: {
                "tenant_id": self.tenant.pk,
                "campaign_id": self.campaign.pk,
                "origins": [f"https://{HOST}"],
            }
        }
        self.enterContext(
            override_settings(
                GIFT_PUBLIC_CAMPAIGNS=public,
                GIFT_REFERRAL_ROUTES=routes,
                GIFT_SHARE_BLOCK_ROUTES=routes,
                POSTMARK_SERVER_TOKEN="local-test-only",
            )
        )
        redis = fakeredis.FakeRedis()
        for target, value in (
            ("notifications.email_queue.tasks.get_redis", redis),
            ("notifications.email_queue.tasks.acquire_rate_token", (True, 0.0)),
            ("orders.services.webshop_checkout.is_pickup_date_available", True),
            ("api.views.webshop_order.verify_turnstile", True),
        ):
            self.enterContext(patch(target, return_value=value))

    # --- Ingangen, elk met een verse browser ----------------------------------

    def _browser(self) -> Client:
        client = Client(enforce_csrf_checks=True, HTTP_HOST=HOST, HTTP_ORIGIN=f"https://{HOST}")
        client.get("/cadeau/csrf/", secure=True)
        return client

    def signup(self, email: str) -> int:
        client = self._browser()
        return client.post(
            "/cadeau/aanmelden/",
            {"email": email, "newsletter_requested": True},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
            secure=True,
        ).status_code

    def share(self, grant: GiftGrant, email: str) -> int:
        token = make_gift_token(self.tenant, grant.pk, purpose="share")
        client = self._browser()
        client.get(f"/cadeau/doorgeven/{token}/", secure=True)
        payload = {
            "email": email,
            "first_name": "Vriend",
            "giver_name": "Sam",
            "send_requested": "true",
            "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        }
        return client.post(
            f"/cadeau/doorgeven/{token}/",
            urlencode(payload),
            content_type="application/x-www-form-urlencoded",
            secure=True,
        ).status_code

    def order_response(
        self, email: str, code: str, key: str, **overrides: Any
    ) -> _MonkeyPatchedWSGIResponse:
        payload = {
            "customer_name": "Klant",
            "customer_email": email,
            "customer_phone": "0612345678",
            "lines": [],
            "fulfilment_type": "pickup",
            "pickup_date": (timezone.localdate() + timedelta(days=2)).isoformat(),
            "pickup_location_id": self.location.pk,
            "gift_code": code,
            "idempotency_key": key,
        }
        payload.update(overrides)
        return Client(HTTP_HOST=HOST, raise_request_exception=False).post(
            "/api/orders/", payload, content_type="application/json", secure=True
        )

    def order(self, email: str, code: str, key: str) -> int:
        return self.order_response(email, code, key).status_code

    def synchronize_creation(self) -> MagicMock:
        """Dwing twee replaymisses af vóór beide echte inserts, zonder een DB-lock vast te houden."""
        barrier = Barrier(2)
        self.creation_errors: list[IntegrityError] = []

        def create(**kwargs: Any) -> tuple[Order, str]:
            barrier.wait(timeout=5)
            try:
                return create_order(**kwargs)
            except IntegrityError as exc:
                self.creation_errors.append(exc)
                raise

        return self.enterContext(
            patch("orders.services.webshop_checkout.create_order", side_effect=create)
        )

    def race(self, *attempts: Callable[[], _Result]) -> list[_Result]:
        """Start alle pogingen tegelijk, elk in een eigen verbinding."""
        barrier = Barrier(len(attempts))

        def run(attempt: Callable[[], _Result]) -> _Result:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = '5s'")
                barrier.wait(timeout=5)
                return attempt()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(attempts)) as pool:
            futures = [pool.submit(run, attempt) for attempt in attempts]
            return [future.result(timeout=30) for future in futures]

    def grant(self, email: str) -> GiftGrant:
        return GiftGrant.objects.get(tenant=self.tenant, email=email)

    def mails_to(self, address: str) -> int:
        return sum(address in message.to for message in mail.outbox)

    # --- Races ---------------------------------------------------------------

    def test_double_signup_gives_one_right_one_consent_and_one_mail(self) -> None:
        results = self.race(
            lambda: self.signup("sam@example.com"),
            lambda: self.signup(" SAM@example.com "),
            lambda: self.signup("Sam@Example.com"),
        )
        self.assertEqual(results, [200, 200, 200])
        self.assertEqual(GiftGrant.objects.filter(tenant=self.tenant).count(), 1)
        self.assertEqual(NewsletterConsent.objects.filter(tenant=self.tenant).count(), 1)
        self.assertEqual(GiftDelivery.objects.filter(tenant=self.tenant).count(), 1)
        self.assertEqual(self.mails_to("sam@example.com"), 1)

    def test_last_slot_goes_to_signup_or_referral_never_both(self) -> None:
        # Alleen bevestigde rechten tellen mee. Bekende nieuwsbrieflezers
        # worden bij aanmelding direct bevestigd; zo concurreren beide paden
        # daadwerkelijk om dezelfde laatste plek.
        for email in ("sam@example.com", "noor@example.com"):
            NewsletterConsent.objects.create(
                tenant=self.tenant,
                email=email,
                status=NewsletterConsent.Status.CONFIRMED,
                confirmed_at=timezone.now(),
                source="reader",
                text_version="earlier",
            )
        self.assertEqual(self.signup("sam@example.com"), 200)
        GiftCampaign.objects.filter(pk=self.campaign.pk).update(issuance_limit=2)
        sam = self.grant("sam@example.com")
        results = self.race(
            lambda: self.signup("noor@example.com"),
            lambda: self.share(sam, "anne@example.com"),
        )
        self.assertEqual(GiftGrant.objects.filter(tenant=self.tenant).count(), 2)
        self.assertEqual(
            GiftGrant.objects.filter(tenant=self.tenant, confirmed_at__isnull=False).count(), 2
        )
        anne = GiftGrant.objects.filter(tenant=self.tenant, email="anne@example.com").first()
        noor = GiftGrant.objects.filter(tenant=self.tenant, email="noor@example.com").first()
        self.assertEqual((anne is None) + (noor is None), 1, results)
        # Wie de plek mist krijgt geen mail; een geweigerde doorgave verbruikt niets.
        self.assertEqual(self.mails_to("anne@example.com"), int(anne is not None))
        self.assertEqual(self.mails_to("noor@example.com"), int(noor is not None))
        if anne is None:
            self.assertEqual(results[1], 400)
            self.assertFalse(GiftGrant.objects.filter(referred_by=sam).exists())

    def test_simultaneous_forwarding_gives_one_recipient(self) -> None:
        self.assertEqual(self.signup("sam@example.com"), 200)
        sam = self.grant("sam@example.com")
        results = self.race(
            lambda: self.share(sam, "anne@example.com"),
            lambda: self.share(sam, "anne@example.com"),
            lambda: self.share(sam, "noor@example.com"),
        )
        recipients = GiftGrant.objects.filter(tenant=self.tenant, referred_by=sam)
        self.assertEqual(recipients.count(), 1, results)
        winner = recipients.get().email
        # Dubbelklik naar dezelfde ontvanger is dezelfde doorgave: één recht, één mail.
        self.assertEqual(self.mails_to(winner), 1)
        loser = "noor@example.com" if winner == "anne@example.com" else "anne@example.com"
        self.assertEqual(self.mails_to(loser), 0)
        self.assertEqual(results.count(400), 1 if winner == "anne@example.com" else 2)

    def test_simultaneous_redemption_gives_one_order_and_one_confirmation(self) -> None:
        self.assertEqual(self.signup("sam@example.com"), 200)
        code = self.grant("sam@example.com").code
        results = self.race(
            lambda: self.order("sam@example.com", code, str(uuid4())),
            lambda: self.order("anne@example.com", code, str(uuid4())),
        )
        self.assertEqual(sorted(results), [201, 400])
        order = Order.objects.get(tenant=self.tenant)
        self.assertEqual(self.grant("sam@example.com").order_id, order.pk)
        self.assertEqual(order.lines.count(), 1)
        self.assertFalse(Payment.objects.filter(order=order).exists())
        confirmations = [m for m in mail.outbox if m.subject == "Je cadeaubroodje is besteld"]
        self.assertEqual(len(confirmations), 1)

    def test_double_click_with_same_key_gives_one_order(self) -> None:
        self.assertEqual(self.signup("sam@example.com"), 200)
        code = self.grant("sam@example.com").code
        key = str(uuid4())
        create = self.synchronize_creation()
        results = self.race(
            lambda: self.order_response("sam@example.com", code, key),
            lambda: self.order_response("sam@example.com", code, key),
        )
        constraints = [
            getattr(getattr(exc.__cause__, "diag", None), "constraint_name", None)
            for exc in self.creation_errors
        ]
        self.assertEqual(
            (sorted(result.status_code for result in results), constraints),
            ([200, 201], ["unique_idempotency_key_per_tenant"]),
        )
        self.assertEqual(create.call_count, 2)
        order = Order.objects.get(tenant=self.tenant)
        self.assertEqual({result.json()["order_id"] for result in results}, {order.pk})
        self.assertFalse(Payment.objects.filter(order=order).exists())
        self.assertEqual(
            {result.json()["tracking_token"] for result in results}, {str(order.tracking_token)}
        )
        confirmations = [m for m in mail.outbox if m.subject == "Je cadeaubroodje is besteld"]
        self.assertEqual(len(confirmations), 1)

    def test_paid_double_click_starts_one_provider_payment_without_confirmation(self) -> None:
        product = self.campaign.product
        product.hide_from_webshop = False
        product.save(update_fields=["hide_from_webshop"])
        PriceCategory.objects.filter(tenant=self.tenant).update(allowed_payment_methods=["mollie"])
        self.tenant.mollie_api_key = "test_local_only"
        self.tenant.save(update_fields=["mollie_api_key"])
        key = str(uuid4())
        create = self.synchronize_creation()

        def payment(*, order: Order, **kwargs: Any) -> tuple[Payment, str]:
            saved = Payment.objects.create(
                order=order, amount=order.total, status="pending", mollie_payment_id="tr_LOCAL"
            )
            return saved, "https://payment.example.test/local"

        def attempt() -> _MonkeyPatchedWSGIResponse:
            return self.order_response(
                "sam@example.com",
                "",
                key,
                payment_method="mollie",
                lines=[{"product_id": product.pk, "quantity": 1}],
            )

        with patch("orders.services.webshop_checkout.PaymentService") as provider:
            provider.return_value.create_payment.side_effect = payment
            # Een replay kan de winnaar vóór diens Payment-opslag zien: geen tweede start.
            provider.return_value.get_pending_checkout_url.return_value = None
            results = self.race(attempt, attempt)
        self.assertEqual(sorted(result.status_code for result in results), [200, 201])
        self.assertEqual(create.call_count, 2)
        self.assertEqual(len(self.creation_errors), 1)
        order = Order.objects.get(tenant=self.tenant)
        self.assertEqual({result.json()["order_id"] for result in results}, {order.pk})
        self.assertEqual(
            {result.json()["tracking_token"] for result in results}, {str(order.tracking_token)}
        )
        self.assertEqual(Payment.objects.filter(order=order).count(), 1)
        provider.return_value.create_payment.assert_called_once()
        self.assertEqual(mail.outbox, [])
