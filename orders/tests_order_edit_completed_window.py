"""Tests voor `OrderEditService.can_edit_lines` versoepelde policy.

Achtergrond: KRS-2026-0119 (BTW-afronding op uitgeleverde wholesale-order
die nog niet gefactureerd was). Bakker moet line-edits kunnen doen op
completed on_account-orders zonder factuur. Zie
`docs/features/completed-onaccount-edit.md`.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Invoice, Order, OrderLine, PickupLocation
from orders.services.order_edit import OrderEditService
from products.models import Product, ProductPrice


class LineEditCompletedWindowTests(MadeFlowTestCase):
    """`can_edit_lines` versoepelt completed on_account-orders zonder factuur.

    Scope: alleen `update_order_lines` en `add_order_line` worden versoepeld.
    `update_pickup_date` / `update_pickup_location` blijven hard geblokkeerd
    op completed (regressie-tests onderaan). Klant-pad blijft strict met
    dubbele defense.
    """

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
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

    def _make_completed_on_account_order(self, *, invoice: Invoice | None = None) -> Order:
        """Order in completed-status, on_account, met 1 regel."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=timezone.localdate() - timedelta(days=1),
            pickup_location=self.location,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("3.50"),
            invoice=invoice,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("3.21"),
            total_price=Decimal("3.21"),
            total_tax=Decimal("0.29"),
            tax_rate=Decimal("0.09"),
        )
        return order

    def _make_invoice(self) -> Invoice:
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-9001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("3.21"),
            total_vat=Decimal("0.29"),
            total_incl_vat=Decimal("3.50"),
        )

    # ----- can_edit_lines predicate -----

    def test_can_edit_lines_returns_true_when_completed_on_account_without_invoice(self) -> None:
        order = self._make_completed_on_account_order()
        self.assertTrue(OrderEditService.can_edit_lines(order))

    def test_can_edit_lines_returns_false_when_completed_on_account_with_invoice(self) -> None:
        invoice = self._make_invoice()
        order = self._make_completed_on_account_order(invoice=invoice)
        self.assertFalse(OrderEditService.can_edit_lines(order))

    def test_can_edit_lines_returns_false_when_completed_mollie_without_invoice(self) -> None:
        order = self._make_completed_on_account_order()
        order.payment_method = "mollie"
        order.save(update_fields=["payment_method"])
        self.assertFalse(OrderEditService.can_edit_lines(order))

    def test_can_edit_lines_returns_false_when_completed_cod_without_invoice(self) -> None:
        order = self._make_completed_on_account_order()
        order.payment_method = "cod"
        order.save(update_fields=["payment_method"])
        self.assertFalse(OrderEditService.can_edit_lines(order))

    def test_can_edit_lines_returns_false_when_delivered_on_account_no_invoice(self) -> None:
        """Delivered blijft hard geblokkeerd, ook met on_account + geen factuur."""
        order = self._make_completed_on_account_order()
        order.status = "delivered"
        order.save(update_fields=["status"])
        self.assertFalse(OrderEditService.can_edit_lines(order))

    def test_can_edit_lines_returns_false_when_completed_no_invoice_with_pending_modification(
        self,
    ) -> None:
        """Pending Mollie-bijbetaling blokkeert ook in het completed-venster."""
        order = self._make_completed_on_account_order()
        order.pending_payment_id = "tr_TEST"
        order.pending_modification_data = {"lines": []}
        order.pending_modification_expires_at = timezone.now() + timedelta(minutes=15)
        order.save(
            update_fields=[
                "pending_payment_id",
                "pending_modification_data",
                "pending_modification_expires_at",
            ]
        )
        self.assertFalse(OrderEditService.can_edit_lines(order))

    def test_can_edit_lines_returns_true_for_processing_orders(self) -> None:
        """Regressie hoofdpad: niet-completed orders blijven gewoon bewerkbaar."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=timezone.localdate() + timedelta(days=30),
            pickup_location=self.location,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        self.assertTrue(OrderEditService.can_edit_lines(order))

    def test_can_edit_unchanged_returns_false_for_completed_on_account_no_invoice(self) -> None:
        """Regressie: `can_edit` blijft completed afwijzen.

        Vangnet zodat `update_pickup_date` en `update_pickup_location`
        (die `can_edit` gebruiken) op completed-orders blijven falen.
        """
        order = self._make_completed_on_account_order()
        self.assertFalse(OrderEditService.can_edit(order))

    # ----- update_order_lines / add_order_line happy + reject -----

    def test_update_order_lines_succeeds_for_completed_on_account_without_invoice(self) -> None:
        order = self._make_completed_on_account_order()
        line = order.lines.first()
        assert line is not None
        service = OrderEditService()
        result = service.update_order_lines(
            order=order,
            updates=[{"line_id": line.id, "quantity": 1, "price": Decimal("3.50")}],
        )
        self.assertTrue(result["success"])
        line.refresh_from_db()
        self.assertEqual(line.quantity, 1)

    def test_add_order_line_succeeds_for_completed_on_account_without_invoice(self) -> None:
        order = self._make_completed_on_account_order()
        service = OrderEditService()
        result = service.add_order_line(order=order, product_id=self.product.id, quantity=2)
        self.assertTrue(result["success"])

    def test_update_order_lines_raises_for_completed_on_account_with_invoice(self) -> None:
        from orders.services.order_edit import OrderEditNotAllowed

        invoice = self._make_invoice()
        order = self._make_completed_on_account_order(invoice=invoice)
        line = order.lines.first()
        assert line is not None
        service = OrderEditService()
        with self.assertRaises(OrderEditNotAllowed):
            service.update_order_lines(
                order=order,
                updates=[{"line_id": line.id, "quantity": 2, "price": Decimal("3.50")}],
            )

    # ----- regressie: pickup_date / pickup_location blijven dicht -----

    def test_update_pickup_date_still_raises_for_completed_on_account_no_invoice(self) -> None:
        from orders.services.order_edit import OrderEditNotAllowed, update_pickup_date

        order = self._make_completed_on_account_order()
        new_date = timezone.localdate() + timedelta(days=7)
        with self.assertRaises(OrderEditNotAllowed):
            update_pickup_date(order, new_date, tenant=self.tenant)

    def test_update_pickup_location_still_raises_for_completed_on_account_no_invoice(self) -> None:
        from orders.services.order_edit import OrderEditNotAllowed, update_pickup_location

        order = self._make_completed_on_account_order()
        other_location = PickupLocation.objects.create(
            name="Andere winkel", type="shop", is_active=True, tenant=self.tenant
        )
        with self.assertRaises(OrderEditNotAllowed):
            update_pickup_location(order, other_location, tenant=self.tenant)

    # ----- klant-pad dubbele defense -----

    def test_update_order_lines_for_customer_raises_when_actor_is_customer_on_completed(
        self,
    ) -> None:
        """Dubbele fail-closed defense: zelfs als _ensure_editable verzwakt wordt,
        mag een klant geen completed-order bewerken via update_order_lines_for_customer.
        """
        from core.models.audit_log import ActorType
        from orders.services.order_edit import OrderEditNotAllowed

        order = self._make_completed_on_account_order()
        service = OrderEditService()
        with self.assertRaises(OrderEditNotAllowed):
            service.update_order_lines_for_customer(
                order=order,
                new_lines=[(self.product.id, 2)],
                actor_type=ActorType.CUSTOMER,
            )


class PostCompletionAuditMarkerTests(MadeFlowTestCase):
    """`log_order_edited_after_completion` marker bij line-edits op completed orders.

    De marker is een extra `AuditLog`-entry met action=edit_after_completion,
    naast de bestaande line-events. Doel: BTW/administratie kan onderscheiden
    of een edit NA uitlevering plaatsvond.
    """

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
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

    def _make_order(self, *, status: str = "completed") -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=timezone.localdate() - timedelta(days=1),
            pickup_location=self.location,
            status=status,
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("3.50"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("3.21"),
            total_price=Decimal("3.21"),
            total_tax=Decimal("0.29"),
            tax_rate=Decimal("0.09"),
        )
        return order

    def test_log_order_edited_after_completion_writes_single_entry(self) -> None:
        """Directe helper-aanroep schrijft één AuditLog met juiste payload."""
        from core.models import AuditLog
        from orders.services.audit import log_order_edited_after_completion

        order = self._make_order(status="completed")
        log_order_edited_after_completion(order)

        entries = AuditLog.objects.filter(
            tenant_id=order.tenant_id, action="edit_after_completion", target_id=order.pk
        )
        self.assertEqual(entries.count(), 1)
        entry = entries.first()
        assert entry is not None
        self.assertEqual(entry.field_changes["order_status_at_edit"], "completed")
        self.assertIsNone(entry.field_changes["invoice_id_at_edit"])
        self.assertEqual(entry.field_changes["payment_method"], "on_account")

    def test_update_order_lines_logs_post_completion_marker_when_status_completed(self) -> None:
        """update_order_lines schrijft marker EN bestaande line-event op completed-order."""
        from core.models import AuditLog

        order = self._make_order(status="completed")
        line = order.lines.first()
        assert line is not None
        service = OrderEditService()
        service.update_order_lines(
            order=order,
            updates=[{"line_id": line.id, "quantity": 2, "price": Decimal("3.50")}],
        )
        marker = AuditLog.objects.filter(
            tenant_id=order.tenant_id, action="edit_after_completion", target_id=order.pk
        )
        line_event = AuditLog.objects.filter(
            tenant_id=order.tenant_id, action="line_quantity_changed", target_id=order.pk
        )
        self.assertEqual(marker.count(), 1)
        self.assertGreaterEqual(line_event.count(), 1)

    def test_add_order_line_logs_post_completion_marker_when_status_completed(self) -> None:
        """Symmetrie: add_order_line schrijft ook de marker op completed-order."""
        from core.models import AuditLog

        order = self._make_order(status="completed")
        service = OrderEditService()
        service.add_order_line(order=order, product_id=self.product.id, quantity=1)
        marker = AuditLog.objects.filter(
            tenant_id=order.tenant_id, action="edit_after_completion", target_id=order.pk
        )
        self.assertEqual(marker.count(), 1)

    def test_update_order_lines_does_not_log_marker_for_processing(self) -> None:
        """Regressie: marker draait NIET op processing-orders.

        Voorkomt dat elke normale qty-wijziging in de inbox een marker krijgt.
        """
        from core.models import AuditLog

        order = self._make_order(status="processing")
        # Processing-order moet pickup_date in toekomst hebben voor can_edit
        order.pickup_date = timezone.localdate() + timedelta(days=7)
        order.save(update_fields=["pickup_date"])
        line = order.lines.first()
        assert line is not None
        service = OrderEditService()
        service.update_order_lines(
            order=order,
            updates=[{"line_id": line.id, "quantity": 2, "price": Decimal("3.50")}],
        )
        marker = AuditLog.objects.filter(
            tenant_id=order.tenant_id, action="edit_after_completion", target_id=order.pk
        )
        self.assertEqual(marker.count(), 0)
        # Bestaande line-event moet wel bestaan
        line_event = AuditLog.objects.filter(
            tenant_id=order.tenant_id, action="line_quantity_changed", target_id=order.pk
        )
        self.assertGreaterEqual(line_event.count(), 1)
