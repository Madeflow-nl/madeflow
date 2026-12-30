"""Tests voor `core/models/audit_log.py::AuditLog` plus order-helpers."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.utils import timezone

from core.models.audit_log import ActorType, AuditLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product, ProductPrice


class AuditLogModelTests(MadeFlowTestCase):
    """Generic FK + tenant-scoping op AuditLog."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1"
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            pickup_date=timezone.localdate() + timedelta(days=2),
            pickup_location=self.location,
        )

    def test_audit_log_create_with_generic_fk(self) -> None:
        """AuditLog.target werkt via GenericForeignKey naar Order."""
        log = AuditLog.objects.create(
            tenant=self.tenant,
            target_content_type=ContentType.objects.get_for_model(Order),
            target_id=self.order.pk,
            actor_type=ActorType.SYSTEM,
            action="line_added",
            field_changes={"line_id": 42},
        )
        self.assertEqual(log.target, self.order)
        self.assertEqual(log.target_id, self.order.pk)
        self.assertEqual(log.action, "line_added")

    def test_audit_log_actor_type_enum_validates(self) -> None:
        """Onbekende actor_type faalt op full_clean()."""
        log = AuditLog(
            tenant=self.tenant,
            target_content_type=ContentType.objects.get_for_model(Order),
            target_id=self.order.pk,
            actor_type="hacker",  # niet in choices
            action="line_added",
        )
        with self.assertRaises(ValidationError):
            log.full_clean()


class AuditLogTenantIsolationTests(TwoTenantTestCase):
    """Logs van tenant A niet zichtbaar voor tenant B via for_tenant()."""

    def test_audit_log_tenant_isolation(self) -> None:
        order_a = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
        )
        order_b = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
        )
        ct = ContentType.objects.get_for_model(Order)
        AuditLog.objects.create(
            tenant=self.tenant,
            target_content_type=ct,
            target_id=order_a.pk,
            actor_type=ActorType.SYSTEM,
            action="line_added",
        )
        AuditLog.objects.create(
            tenant=self.other_tenant,
            target_content_type=ct,
            target_id=order_b.pk,
            actor_type=ActorType.SYSTEM,
            action="line_added",
        )
        a_logs = list(AuditLog.objects.for_tenant(self.tenant))
        b_logs = list(AuditLog.objects.for_tenant(self.other_tenant))
        self.assertEqual(len(a_logs), 1)
        self.assertEqual(len(b_logs), 1)
        self.assertEqual(a_logs[0].target_id, order_a.pk)
        self.assertEqual(b_logs[0].target_id, order_b.pk)


class OrderAuditHelpersTests(MadeFlowTestCase):
    """Per-domein-helpers in orders/services/audit.py schrijven naar AuditLog."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1"
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("3.50"),
            pickup_date=timezone.localdate() + timedelta(days=3),
            pickup_location=self.location,
        )
        self.line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("3.50"),
            total_price=Decimal("7.00"),
            total_tax=Decimal("0.63"),
            tax_rate=Decimal("0.0900"),
        )

    def test_log_order_line_added_helper_writes_correct_action(self) -> None:
        from orders.services.audit import log_order_line_added

        log_order_line_added(self.order, self.line, actor_type=ActorType.STAFF)

        log = AuditLog.objects.for_tenant(self.tenant).first()
        assert log is not None
        self.assertEqual(log.action, "line_added")
        self.assertEqual(log.actor_type, ActorType.STAFF)
        self.assertEqual(log.target, self.order)
        self.assertEqual(log.field_changes["line_id"], self.line.id)
        self.assertEqual(log.field_changes["product_id"], self.product.id)
        self.assertEqual(log.field_changes["quantity"], 2)

    def test_log_pickup_date_changed_helper_records_old_new(self) -> None:
        from orders.services.audit import log_pickup_date_changed

        old_date = date(2026, 5, 16)
        new_date = date(2026, 5, 18)
        log_pickup_date_changed(self.order, old_date, new_date, actor_type=ActorType.CUSTOMER)

        log = AuditLog.objects.for_tenant(self.tenant).first()
        assert log is not None
        self.assertEqual(log.action, "pickup_date_changed")
        self.assertEqual(log.actor_type, ActorType.CUSTOMER)
        self.assertEqual(log.field_changes["pickup_date"]["old"], "2026-05-16")
        self.assertEqual(log.field_changes["pickup_date"]["new"], "2026-05-18")
