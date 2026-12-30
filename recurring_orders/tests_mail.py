"""Tests voor de email-queue renderer render_auto_recurring_order_created."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.urls import resolve
from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from notifications.context.recurring_orders import (
    build_recurring_closure_shifted_context,
    build_recurring_order_cancelled_by_closure_context,
)
from notifications.email_queue._renderers import (
    render_auto_recurring_order_created,
    render_auto_recurring_paused,
)
from notifications.exceptions import MailgunPermanent
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import PriceCategory, Product, ProductPrice, VatCategory
from recurring_orders.models import OrderSchedule


def _make_order_with_line(
    tenant: Tenant, customer: Customer, vat_cat: VatCategory, price_cat: PriceCategory
) -> Order:
    product = Product.objects.create(
        tenant=tenant, name="Brood", vat_category=vat_cat, is_active=True
    )
    ProductPrice.objects.create(product=product, category=price_cat, price=Decimal("5.00"))
    location = PickupLocation.objects.create(
        tenant=tenant, name="Bakkerij", address="Teststraat 1, 1234 AB Teststad"
    )
    order = Order.objects.create(
        tenant=tenant,
        customer=customer,
        status="processing",
        payment_method="on_account",
        order_date=timezone.now(),
        total=Decimal("10.00"),
        fulfilment_type="pickup",
        pickup_date=date(2026, 6, 1),
        pickup_location=location,
    )
    OrderLine.objects.create(
        order=order,
        product=product,
        quantity=2,
        unit_price=Decimal("5.00"),
        total_price=Decimal("10.00"),
        total_tax=Decimal("0.41"),
        tax_rate=Decimal("0.0900"),
    )
    return order


def _make_schedule(tenant: Tenant, customer: Customer, template: Order) -> OrderSchedule:
    return OrderSchedule.objects.create(
        tenant=tenant,
        customer=customer,
        template_order=template,
        frequency="weekly",
        start_date=timezone.localdate(),
        next_run_date=timezone.localdate(),
        created_by_tenant=True,
    )


class RendererHappyPathTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order = _make_order_with_line(
            self.tenant, self.customer, self.vat_laag, self.price_category
        )
        self.schedule = _make_schedule(self.tenant, self.customer, self.order)

    def test_returns_four_tuple(self) -> None:
        result = render_auto_recurring_order_created(
            self.tenant.id, {"order_id": self.order.id, "schedule_id": self.schedule.id}
        )
        self.assertEqual(len(result), 4)
        subject, html, plain, from_email = result
        self.assertIsInstance(subject, str)
        self.assertIsInstance(html, str)
        self.assertIsInstance(plain, str)
        self.assertIsInstance(from_email, str)

    def test_plain_text_not_empty(self) -> None:
        _, _, plain, _ = render_auto_recurring_order_created(
            self.tenant.id, {"order_id": self.order.id, "schedule_id": self.schedule.id}
        )
        self.assertGreater(len(plain.strip()), 0)

    def test_html_contains_manage_url_path(self) -> None:
        _, html, _, _ = render_auto_recurring_order_created(
            self.tenant.id, {"order_id": self.order.id, "schedule_id": self.schedule.id}
        )
        self.assertIn("/account/bestellingen/#vaste-bestelling", html)
        self.assertNotIn("mijn-herhalingen", html)

    def test_subject_noemt_de_bestelling_van_die_dag(self) -> None:
        subject, _, _, _ = render_auto_recurring_order_created(
            self.tenant.id, {"order_id": self.order.id, "schedule_id": self.schedule.id}
        )
        self.assertEqual(subject, "Je bestelling van ma 1 jun staat klaar")


class RendererErrorTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order = _make_order_with_line(
            self.tenant, self.customer, self.vat_laag, self.price_category
        )
        self.schedule = _make_schedule(self.tenant, self.customer, self.order)

    def test_missing_order_id_raises(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_auto_recurring_order_created(self.tenant.id, {"schedule_id": self.schedule.id})

    def test_missing_schedule_id_raises(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_auto_recurring_order_created(self.tenant.id, {"order_id": self.order.id})

    def test_order_not_found_raises(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_auto_recurring_order_created(
                self.tenant.id, {"order_id": 9999999, "schedule_id": self.schedule.id}
            )

    def test_schedule_not_found_raises(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_auto_recurring_order_created(
                self.tenant.id, {"order_id": self.order.id, "schedule_id": 9999999}
            )


class RendererTenantMismatchTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order_a = _make_order_with_line(
            self.tenant, self.customer, self.vat_laag, self.price_category
        )
        self.schedule_a = _make_schedule(self.tenant, self.customer, self.order_a)

    def test_tenant_mismatch_on_order_raises(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_auto_recurring_order_created(
                self.other_tenant.id,
                {"order_id": self.order_a.id, "schedule_id": self.schedule_a.id},
            )


class PausedRendererHappyPathTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order = _make_order_with_line(
            self.tenant, self.customer, self.vat_laag, self.price_category
        )
        self.schedule = _make_schedule(self.tenant, self.customer, self.order)

    def _render(self) -> tuple[str, str, str, str]:
        return render_auto_recurring_paused(
            self.tenant.id, {"schedule_id": self.schedule.id, "resume_date": "2026-07-15"}
        )

    def test_returns_four_tuple(self) -> None:
        result = self._render()
        self.assertEqual(len(result), 4)
        subject, html, plain, from_email = result
        self.assertIsInstance(subject, str)
        self.assertIsInstance(html, str)
        self.assertIsInstance(plain, str)
        self.assertIsInstance(from_email, str)

    def test_plain_text_not_empty(self) -> None:
        _, _, plain, _ = self._render()
        self.assertGreater(len(plain.strip()), 0)

    def test_html_contains_manage_url_and_resume_date(self) -> None:
        _, html, _, _ = self._render()
        self.assertIn("/account/bestellingen/#vaste-bestelling", html)
        self.assertNotIn("mijn-herhalingen", html)
        self.assertIn("juli 2026", html)

    def test_subject_mentions_gepauzeerd(self) -> None:
        subject, _, _, _ = self._render()
        self.assertIn("gepauzeerd", subject.lower())


class PausedRendererErrorTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order = _make_order_with_line(
            self.tenant, self.customer, self.vat_laag, self.price_category
        )
        self.schedule = _make_schedule(self.tenant, self.customer, self.order)

    def test_missing_schedule_id_raises(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_auto_recurring_paused(self.tenant.id, {"resume_date": "2026-07-15"})

    def test_missing_resume_date_raises(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_auto_recurring_paused(self.tenant.id, {"schedule_id": self.schedule.id})

    def test_unparseable_resume_date_raises(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_auto_recurring_paused(
                self.tenant.id, {"schedule_id": self.schedule.id, "resume_date": "geen-datum"}
            )

    def test_schedule_not_found_raises(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_auto_recurring_paused(
                self.tenant.id, {"schedule_id": 9999999, "resume_date": "2026-07-15"}
            )


class PausedRendererTenantMismatchTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order_a = _make_order_with_line(
            self.tenant, self.customer, self.vat_laag, self.price_category
        )
        self.schedule_a = _make_schedule(self.tenant, self.customer, self.order_a)

    def test_tenant_mismatch_raises(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_auto_recurring_paused(
                self.other_tenant.id,
                {"schedule_id": self.schedule_a.id, "resume_date": "2026-07-15"},
            )


class BeheerKnopLinkTests(MadeFlowTestCase):
    """De knop "Beheer je herhaling" moet op een bestaande shop-pagina landen (was 404)."""

    def setUp(self) -> None:
        super().setUp()
        self.order = _make_order_with_line(
            self.tenant, self.customer, self.vat_laag, self.price_category
        )
        self.schedule = _make_schedule(self.tenant, self.customer, self.order)

    def _assert_bestaande_shoproute(self, manage_url: str) -> None:
        # Sinds COMMIT_23: het blok op Mijn bestellingen (anker), een bestaande shop-route.
        pad, _, anker = ("/" + manage_url.split("/", 3)[3]).partition("#")
        self.assertEqual(resolve(pad, urlconf="shop.urls").url_name, "shop-orders")
        self.assertEqual(anker, "vaste-bestelling")

    def test_sluiting_verschoven_linkt_naar_mijn_herhalingen(self) -> None:
        context = build_recurring_closure_shifted_context(
            self.schedule, date(2026, 7, 1), date(2026, 7, 2), None
        )
        self._assert_bestaande_shoproute(context["manage_url"])

    def test_vervallen_door_sluiting_linkt_naar_mijn_herhalingen(self) -> None:
        context = build_recurring_order_cancelled_by_closure_context(
            self.schedule, date(2026, 7, 1), date(2026, 7, 8), None
        )
        self._assert_bestaande_shoproute(context["manage_url"])
