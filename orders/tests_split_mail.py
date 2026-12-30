"""Tests voor de mail-side-effects bij order-splitsen.

Verifieert dat:
- Handmatig gesplitste orders een klant-bevestigingsmail per child sturen
  (de oorspronkelijke bug, getraced naar ``status=order.status`` in
  ``_create_child_orders_in_db``).
- Bakker-mail NIET wordt verstuurd voor children (created_via=STAFF_BACKOFFICE).
- Auto-factuur NIET wordt aangemaakt per child (skip_auto_invoice=True in
  de finalize-transitie; verzamelfactuur blijft op parent-niveau).
- Recurring-parent split-children skippen mail, gemarkeerd in mail_status.

EmailDeliveryLog wordt in productie alleen via de Mailgun-webhook
aangemaakt (zie notifications/views.py), niet synchroon bij send_email.
In deze tests checken we daarom op twee onafhankelijke niveaus:
``mail.outbox`` (locmem-backend) EN ``confirmation_email_sent_at`` op het
child-record (atomic guard in OrderStatusService._send_processing_emails).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.core import mail
from django.test import override_settings
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderCreatedVia, OrderLine, PickupLocation, SplitOperationLog
from orders.services.order_split import OrderSplitService
from products.models import Product


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class SplitMailTriggerTests(MadeFlowTestCase):
    """Service-laag tests voor mail-trigger bij splitsen."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BROOD-01",
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.parent = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=date.today(),
            pickup_location=self.location,
            total=Decimal("30.00"),
            total_tax=Decimal("2.48"),
            payment_method="mollie",
        )
        self.line = OrderLine.objects.create(
            order=self.parent,
            product=self.product,
            quantity=4,
            unit_price=Decimal("5.00"),
            total_price=Decimal("20.00"),
            total_tax=Decimal("1.65"),
            tax_rate=Decimal("0.0900"),
        )
        mail.outbox = []

    def _do_split(self, *, child_count: int = 2) -> tuple[list[Order], dict[str, Any]]:
        """Voer een split uit en retourneer (children, result)."""
        service = OrderSplitService()
        today = date.today().isoformat()
        # 2-way split met line.quantity=4: elke child krijgt 2.
        allocations = {self.line.id: {"1": 2, "2": 2}}
        pickup_dates: dict[str, str | None] = {str(i + 1): today for i in range(child_count)}
        result = service.execute_split(
            order=self.parent,
            child_count=child_count,
            allocations=allocations,
            child_pickup_dates=pickup_dates,
            actor=self.user,
        )
        self.parent.refresh_from_db()
        children = list(Order.objects.filter(split_parent=self.parent).order_by("pk"))
        return children, result

    @patch("orders.services._order_confirmation_email.enqueue")
    def test_split_sends_confirmation_to_customer_per_child(self, mock_enqueue: Any) -> None:
        """Twee children = twee klant-bevestigingen via de queue + sent_at op elke child.

        Dubbel-niveau-check: de enqueue-laag (de bevestiging loopt sinds C7a via
        de email-queue, niet meer direct naar mail.outbox) en
        confirmation_email_sent_at (DB-state, atomic guard). Beide moeten gevuld
        zijn - een mock van één niveau kan niet beide bedotten.
        """
        with self.captureOnCommitCallbacks(execute=True):
            children, result = self._do_split()
        self.assertTrue(result["split_ok"], f"Split mislukt: {result}")
        self.assertEqual(len(children), 2)
        self.assertEqual(mock_enqueue.call_count, 2)
        self.assertEqual(
            {call.kwargs["mail_type"] for call in mock_enqueue.call_args_list},
            {"order_confirmation"},
        )
        for child in children:
            self.assertIsNotNone(
                child.confirmation_email_sent_at,
                f"Child {child.pk} mist confirmation_email_sent_at",
            )

    def test_split_does_not_send_bakery_notification(self) -> None:
        """Children krijgen created_via=STAFF_BACKOFFICE; bakker-mail wordt geskipt."""
        children, _ = self._do_split()
        bakery_subjects = [m for m in mail.outbox if "nieuwe bestelling" in m.subject.lower()]
        self.assertEqual(bakery_subjects, [], "Bakker-mail mag NIET verstuurd worden bij split")
        for child in children:
            self.assertIsNone(
                child.bakery_notification_sent_at,
                f"Child {child.pk} heeft onverwachts bakery_notification_sent_at",
            )

    def test_split_does_not_auto_create_invoice(self) -> None:
        """skip_auto_invoice=True in finalize-transitie voorkomt factuur per child."""
        # Markeer parent als wants_invoice zodat de normale flow WEL factuur zou maken
        self.parent.wants_invoice = True
        self.parent.save(update_fields=["wants_invoice"])
        # Plant wants_invoice ook op children door op parent te zetten vóór split.
        # Het belangrijke is dat _auto_create_invoice geskipt wordt; de children
        # erven wants_invoice via attribute van de parent niet, maar zelfs als ze
        # het zouden hebben, mag er geen invoice komen.
        children, _ = self._do_split()
        for child in children:
            self.assertIsNone(
                child.invoice,
                f"Child {child.pk} heeft onverwachts een invoice (skip_auto_invoice gefaald)",
            )

    def test_split_onbetaalde_mollie_valt_terug_op_not_paid(self) -> None:
        """Niet-betaalde Mollie-moeder (geen Payment) -> children 'not_paid', vlag False.

        Overerving (COMMIT_5): een betaalde moeder zou de methode + vlag doorgeven,
        maar deze parent heeft geen paid Payment (``is_paid`` False), dus de kinderen
        vallen terug op ``not_paid`` zodat de finalize-grendel niet blokkeert.
        """
        self.assertEqual(self.parent.payment_method, "mollie")
        self.assertFalse(self.parent.is_paid)
        children, _ = self._do_split()
        for child in children:
            self.assertEqual(
                child.payment_method,
                "not_paid",
                f"Child {child.pk} heeft payment_method={child.payment_method!r}, "
                f"verwacht 'not_paid' (terugval onbetaalde Mollie)",
            )
            self.assertFalse(child.paid_via_split_parent)

    def test_split_creates_children_with_created_via_staff_backoffice(self) -> None:
        """Children worden bewust als staff-aangemaakt gemarkeerd (geen bakker-mail)."""
        children, _ = self._do_split()
        for child in children:
            self.assertEqual(child.created_via, OrderCreatedVia.STAFF_BACKOFFICE)

    def test_split_recurring_parent_skips_mail_but_marks_skipped(self) -> None:
        """Recurring parent: children krijgen geen mail, mail_status='skipped_recurring'."""
        self.parent.created_via = OrderCreatedVia.RECURRING_CRON
        self.parent.save(update_fields=["created_via"])
        children, result = self._do_split()
        self.assertEqual(len(mail.outbox), 0, "Recurring-parent split mag GEEN mail sturen")
        operation_id = result["operation_id"]
        log = SplitOperationLog.objects.get(operation_id=operation_id)
        assert log.response_summary_json is not None
        mail_status = log.response_summary_json["mail_status"]
        for child in children:
            self.assertEqual(
                mail_status[child.order_number],
                "skipped_recurring",
                f"Child {child.order_number} mist 'skipped_recurring' marker",
            )

    def test_split_log_includes_mail_status_per_child(self) -> None:
        """response_summary_json['mail_status'] bevat entry per child, key=order_number."""
        children, result = self._do_split()
        log = SplitOperationLog.objects.get(operation_id=result["operation_id"])
        assert log.response_summary_json is not None
        mail_status = log.response_summary_json["mail_status"]
        self.assertEqual(set(mail_status.keys()), {c.order_number for c in children})
        for status in mail_status.values():
            self.assertEqual(status, "sent")

    def test_split_response_uses_order_number_not_id(self) -> None:
        """display_number matcht ``^#[A-Z]{2,3}-\\d{4}-\\d{4}$`` (geen pure numerieke id)."""
        import re

        _, result = self._do_split()
        pattern = re.compile(r"^#[A-Z]{2,3}-\d{4}-\d{4}$")
        for child_entry in result["children"]:
            self.assertRegex(child_entry["display_number"], pattern)

    def test_split_operation_log_mail_status_summary(self) -> None:
        """mail_status_summary buckets children naar sent/failed/skipped."""
        children, result = self._do_split()
        log = SplitOperationLog.objects.get(operation_id=result["operation_id"])
        summary = log.mail_status_summary
        self.assertEqual(set(summary.keys()), {"sent", "failed", "skipped"})
        self.assertEqual(set(summary["sent"]), {c.order_number for c in children})
        self.assertEqual(summary["failed"], [])
        self.assertEqual(summary["skipped"], [])

    def test_mail_status_summary_handles_missing_payload(self) -> None:
        """Log zonder response_summary_json geeft lege buckets, geen exception."""
        log = SplitOperationLog.objects.create(parent_order=self.parent, status="FAILED")
        self.assertEqual(
            log.mail_status_summary,
            {"sent": [], "failed": [], "skipped": []},
        )
