"""Tests voor de footer-acties (context-helper + gerenderde mails + queue-pad)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import connection
from django.template.loader import render_to_string
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounts.models import CustomerAccount
from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from notifications.context import (
    build_baking_reminder_context,
    build_order_cancelled_context,
    build_order_confirmation_context,
    build_order_reminder_context,
    build_order_shipped_context,
    build_ready_for_pickup_context,
)
from notifications.context._footer import build_footer_context
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


class FooterContextHelperTests(MadeFlowTestCase):
    def test_afmeld_url_bevat_nieuw_token_en_soort(self) -> None:
        ctx = build_footer_context(self.customer, self.tenant, afmeld_soort="bak")
        self.assertIn(str(self.customer.email_pref_token), ctx["afmeld_url"])
        self.assertIn("/account/mail/afmelden/", ctx["afmeld_url"])
        self.assertTrue(ctx["afmeld_url"].endswith("/bak/"))

    def test_geen_afmeld_url_zonder_soort(self) -> None:
        ctx = build_footer_context(self.customer, self.tenant, afmeld_soort=None)
        self.assertNotIn("afmeld_url", ctx)

    def test_voorkeuren_url_alleen_bij_actief_account(self) -> None:
        # zonder account: geen voorkeuren-knop
        ctx = build_footer_context(self.customer, self.tenant, afmeld_soort="bak")
        self.assertNotIn("voorkeuren_url", ctx)

        user = User.objects.create_user(username="footer-acc@test.nl", password="x")
        account = CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant, is_active=True
        )
        ctx = build_footer_context(self.customer, self.tenant, afmeld_soort="bak")
        self.assertIn("/account/auto-login/", ctx["voorkeuren_url"])
        self.assertIn("doel=instellingen", ctx["voorkeuren_url"])

        # inactief account: geen voorkeuren-knop
        account.is_active = False
        account.save(update_fields=["is_active"])
        ctx = build_footer_context(self.customer, self.tenant, afmeld_soort="bak")
        self.assertNotIn("voorkeuren_url", ctx)

    def test_lege_context_zonder_email(self) -> None:
        self.customer.email = ""
        ctx = build_footer_context(self.customer, self.tenant, afmeld_soort="bak")
        self.assertEqual(ctx, {})

    def test_max_een_extra_query(self) -> None:
        user = User.objects.create_user(username="footer-q@test.nl", password="x")
        CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant, is_active=True
        )
        self.customer.refresh_from_db()  # reset FK-cache
        with CaptureQueriesContext(connection) as ctx:
            build_footer_context(self.customer, self.tenant, afmeld_soort="bak")
        self.assertLessEqual(len(ctx.captured_queries), 1)


class _MailFixtureBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        user = User.objects.create_user(username="mail-fix@test.nl", password="x")
        CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant, is_active=True
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Croissant", sku="CROI-FTR", is_active=True
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date=(timezone.now() + timedelta(days=1)).date(),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("7.50"),
            fulfilment_type="pickup",
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("2.50"),
            total_price=Decimal("5.00"),
        )


class FooterRenderTests(_MailFixtureBase):
    def test_baking_reminder_heeft_beide_knoppen(self) -> None:
        html = render_to_string(
            "emails/baking_reminder.html", build_baking_reminder_context(self.order)
        )
        self.assertIn("Afmelden", html)
        self.assertIn("E-mailvoorkeuren", html)
        self.assertIn("/account/mail/afmelden/", html)

    def test_order_confirmed_heeft_alleen_voorkeuren(self) -> None:
        """Transactioneel: alleen voorkeuren-knop via default-block (anker voor COMMIT_6)."""
        html = render_to_string(
            "emails/order_confirmed_pickup.html", build_order_confirmation_context(self.order)
        )
        self.assertIn("E-mailvoorkeuren", html)
        self.assertNotIn("/account/mail/afmelden/", html)


class OrderReminderTokenTests(MadeFlowTestCase):
    def test_afmeld_url_gebruikt_nieuw_token_niet_oud(self) -> None:
        user = User.objects.create_user(username="reminder-tok@test.nl", password="x")
        account = CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant, is_active=True, reminder_days=[2]
        )
        ctx = build_order_reminder_context(account)
        self.assertIn(str(self.customer.email_pref_token), ctx["afmeld_url"])
        self.assertTrue(ctx["afmeld_url"].endswith("/bestelherinnering/"))
        self.assertNotIn(str(account.reminder_unsubscribe_token), ctx["afmeld_url"])
        self.assertNotIn("unsubscribe_url", ctx)


class TransactionalFooterMatrixTests(_MailFixtureBase):
    """Transactionele klantmails: voorkeuren-knop (bij account), NOOIT afmeld-knop."""

    # (template, context-builder) - allemaal order-only builders
    CASES = [
        ("emails/order_confirmed_pickup.html", build_order_confirmation_context),
        ("emails/ready_for_pickup.html", build_ready_for_pickup_context),
        ("emails/order_shipped.html", build_order_shipped_context),
        ("emails/order_cancelled.html", build_order_cancelled_context),
    ]

    def test_alleen_voorkeuren_geen_afmeld(self) -> None:
        for template, builder in self.CASES:
            with self.subTest(template=template):
                html = render_to_string(template, builder(self.order))
                self.assertIn("E-mailvoorkeuren", html, template)
                self.assertNotIn("/account/mail/afmelden/", html, template)


class GeenFooterOverrideTests(_MailFixtureBase):
    """De zakelijke/wachtwoord-mails overriden het footer-block leeg.

    We renderen met een context die WEL voorkeuren_url heeft (order-klant met
    actief account); als de knop dan tóch ontbreekt, werkt de leeg-override.
    """

    OVERRIDE_TEMPLATES = [
        "emails/invoice_reminder.html",
        "emails/invoice_email.html",
        "emails/credit_note_email.html",
        "notifications/account_welcome.html",
    ]

    def test_geen_footer_knoppen(self) -> None:
        ctx = build_order_confirmation_context(self.order)
        self.assertIn("voorkeuren_url", ctx)  # sanity: zonder override ZOU de knop er zijn
        for template in self.OVERRIDE_TEMPLATES:
            with self.subTest(template=template):
                html = render_to_string(template, ctx)
                self.assertNotIn("E-mailvoorkeuren", html, template)
                self.assertNotIn("/account/mail/afmelden/", html, template)


class NoAccountFooterTests(MadeFlowTestCase):
    """Klant zonder account: transactionele mail toont GEEN footer-knoppen."""

    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        # self.customer heeft GEEN CustomerAccount
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel NA", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", sku="NA-FTR", is_active=True
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date=(timezone.now() + timedelta(days=1)).date(),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            fulfilment_type="pickup",
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
        )

    def test_zonder_account_geen_voorkeuren_knop(self) -> None:
        html = render_to_string(
            "emails/order_confirmed_pickup.html", build_order_confirmation_context(self.order)
        )
        self.assertNotIn("E-mailvoorkeuren", html)
        self.assertNotIn("/account/mail/afmelden/", html)


class QueuePadFooterTests(_MailFixtureBase):
    def test_queue_renderer_rendert_voorkeuren_footer(self) -> None:
        """De email-queue herbouwt context op verzendmoment -> footer komt mee."""
        from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY

        self.order.status = "ready_pickup"
        self.order.save(update_fields=["status"])
        renderer = MAIL_TYPE_REGISTRY["ready_for_pickup"]
        # Tekst-renderer geeft een 4-tuple; slice op de eerste vier sinds het
        # renderer-contract optioneel een vijfde element (bijlage) kent.
        _subject, html_body, _plain, _from = renderer(self.tenant.id, {"order_id": self.order.id})[
            :4
        ]
        self.assertIn("E-mailvoorkeuren", html_body)
        self.assertIn("doel=instellingen", html_body)
