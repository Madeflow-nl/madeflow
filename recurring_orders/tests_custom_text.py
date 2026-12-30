"""Tests voor custom_text op ScheduleTemplateLine (COMMIT_8).

Schedule krijgt statisch tekst per template-line; cron-generator kopieert
deze tekst naar elke nieuwe OrderLine en haalt de fee LIVE uit
Product.custom_text_fee (geen snapshot op de schedule).

Klok bevroren via `FrozenTimeMixin`: de vaste afhaaldatum hieronder moet in de
toekomst liggen, anders schuift de verleden-datum-guard in `generate_due_order`
hem door en komt er geen order. Met de live klok verliep deze test vanzelf zodra
de gekozen datum voorbij was.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from accounts.models import CustomerAccount
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recurring_orders.models import ScheduleTemplate, ScheduleTemplateLine
from recurring_orders.services import generate_due_order
from recurring_orders.tests_command import (
    _make_pickup_location,
    _make_product,
    _make_schedule,
    _make_template_order,
)


class RecurringCustomTextTests(FrozenTimeMixin, MadeFlowTestCase):
    """ScheduleTemplateLine.custom_text -> OrderLine via cron-generator."""

    def setUp(self) -> None:
        super().setUp()
        self.product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.product.allows_custom_text = True
        self.product.custom_text_fee = Decimal("2.50")
        self.product.save()
        self.location = _make_pickup_location(self.tenant)
        self.template_order = _make_template_order(
            self.tenant, self.customer, self.product, self.location
        )
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        self.schedule = _make_schedule(
            self.tenant, self.customer, self.template_order, next_run=date(2026, 6, 1)
        )
        # ScheduleTemplate is auto-aangemaakt door _make_schedule via backfill;
        # we vervangen line.custom_text om de feature te testen.
        template = self.schedule.template
        assert template is not None, "Backfill faalde -- schedule heeft geen template"
        self.template: ScheduleTemplate = template
        line = self.template.lines.first()
        assert line is not None, "Template heeft geen lines na backfill"
        self.line: ScheduleTemplateLine = line

    @patch("recurring_orders.services.generate.enqueue")
    def test_custom_text_copied_to_orderline(self, _enqueue: MagicMock) -> None:
        """Tekst op schedule-line wordt statisch gekopieerd naar gegenereerde OrderLine."""
        self.line.custom_text = "Voor opa"
        self.line.save()

        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(self.schedule)
        assert order is not None
        ol = order.lines.get(product=self.product)
        self.assertEqual(ol.custom_text, "Voor opa")

    @patch("recurring_orders.services.generate.enqueue")
    def test_fee_is_live_not_snapshot(self, _enqueue: MagicMock) -> None:
        """Fee komt uit huidige Product.custom_text_fee bij elke generatie.

        Bakker verhoogt fee na schedule-aanmaak: volgende generatie pakt nieuwe
        fee, niet een oude snapshot van de schedule-line.
        """
        self.line.custom_text = "Sarah"
        self.line.save()
        # Verhoog fee NA schedule-aanmaak; oude orders behouden hun snapshot
        # maar nieuwe generatie pakt de nieuwe fee.
        self.product.custom_text_fee = Decimal("5.00")
        self.product.save()

        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(self.schedule)
        assert order is not None
        ol = order.lines.get(product=self.product)
        self.assertEqual(ol.custom_text, "Sarah")
        self.assertEqual(ol.custom_text_fee, Decimal("5.00"))

    @patch("recurring_orders.services.generate.enqueue")
    def test_no_text_no_fee(self, _enqueue: MagicMock) -> None:
        """ScheduleTemplateLine zonder custom_text: OrderLine ook zonder, fee=0."""
        # default: line.custom_text is None
        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(self.schedule)
        assert order is not None
        ol = order.lines.get(product=self.product)
        self.assertIsNone(ol.custom_text)
        self.assertEqual(ol.custom_text_fee, Decimal("0.00"))
