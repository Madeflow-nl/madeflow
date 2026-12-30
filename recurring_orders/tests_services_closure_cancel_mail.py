"""Meldingen bij een sluiting die bestellingen laat vervallen (COMMIT_10).

De klant hoort welke dag vervalt en wanneer de volgende keer is; de bakker
krijgt één gebundelde melding. De tekst van een stille sluiting mag nooit naar
buiten: dat is een intern briefje.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from alerts.models import Alert
from announcements.models import Announcement
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import Product, ProductPrice
from recurring_orders.models import OrderSchedule, ScheduleOrderLink
from recurring_orders.services.closure_cancel import (
    CancelledSchedule,
    CancelSummary,
    notify_closure_cancellations,
)
from recurring_orders.services.create import create_schedule

_ENQUEUE = "notifications.email_queue.enqueue.enqueue"
RUN_DAY = date(2026, 5, 8)


class ClosureCancelMailTests(FrozenTimeMixin, MadeFlowTestCase):
    """Eén mail per vervallen dag, met de juiste tekst."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "marieke@example.com"
        self.customer.save(update_fields=["email"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="De Lindehoeve", address="Lindeweg 3, Teststad"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Lebrain", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("8.00")
        )
        template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("8.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 1),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=template_order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("8.00"),
            total_price=Decimal("8.00"),
            total_tax=Decimal("0.66"),
            tax_rate=Decimal("0.0900"),
        )
        self.schedule: OrderSchedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=RUN_DAY,
            created_by_tenant=True,
        )
        self.schedule.refresh_from_db()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="cancelled",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("8.72"),
            fulfilment_type="pickup",
            pickup_date=RUN_DAY,
            pickup_location=self.location,
        )
        ScheduleOrderLink.objects.create(schedule=self.schedule, order=self.order, run_date=RUN_DAY)
        self.summary = CancelSummary(
            per_schedule=[
                CancelledSchedule(
                    schedule_id=self.schedule.pk,
                    customer_name=self.customer.name,
                    dates=[RUN_DAY],
                    next_run_date=date(2026, 5, 15),
                )
            ]
        )

    def _sluiting(self, *, zichtbaar: bool, body: str = "Wij zijn dicht wegens vakantie.") -> None:
        Announcement.objects.create(
            tenant=self.tenant,
            title="Gesloten",
            body=body,
            start_date=date(2026, 5, 7),
            end_date=date(2026, 5, 9),
            blocks_orders=True,
            is_active=True,
            show_on_website=zichtbaar,
        )

    def test_een_mail_per_vervallen_dag(self) -> None:
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            notify_closure_cancellations(self.tenant, self.summary)

        self.assertEqual(mock_enqueue.call_count, 1)
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(
            kwargs["idempotency_key"],
            f"recurring-closure-cancel:{self.schedule.pk}:2026-05-08",
        )
        self.assertEqual(set(kwargs["context_ids"]), {"schedule_id", "cancelled_date", "next_date"})

    def test_tweede_ronde_geeft_dezelfde_sleutel(self) -> None:
        """Herhaalde cron-beurten mailen de klant niet opnieuw."""
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            notify_closure_cancellations(self.tenant, self.summary)
            notify_closure_cancellations(self.tenant, self.summary)
        sleutels = {call.kwargs["idempotency_key"] for call in mock_enqueue.call_args_list}
        self.assertEqual(len(sleutels), 1)

    def test_klant_zonder_email_geeft_geen_mail(self) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            notify_closure_cancellations(self.tenant, self.summary)
        mock_enqueue.assert_not_called()

    def test_bakker_krijgt_een_gebundelde_melding(self) -> None:
        with patch(_ENQUEUE), self.captureOnCommitCallbacks(execute=True):
            notify_closure_cancellations(self.tenant, self.summary)

        alert = Alert.objects.get(tenant=self.tenant, alert_type="recurring_closure_cancelled")
        self.assertIn("1 vaste bestellingen", alert.title)

    def test_lege_samenvatting_meldt_niets(self) -> None:
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            notify_closure_cancellations(self.tenant, CancelSummary())
        mock_enqueue.assert_not_called()
        self.assertEqual(Alert.objects.count(), 0)

    def _render(self) -> tuple[str, str]:
        from notifications.email_queue._renderers_recurring import (
            render_recurring_order_cancelled_by_closure,
        )

        subject, html, _plain, _from = render_recurring_order_cancelled_by_closure(
            self.tenant.id,
            {
                "schedule_id": self.schedule.pk,
                "cancelled_date": "2026-05-08",
                "next_date": "2026-05-15",
            },
        )
        return subject, html

    def test_mail_noemt_de_vervallen_dag_en_de_volgende(self) -> None:
        self._sluiting(zichtbaar=True)
        _subject, html = self._render()
        self.assertIn("vrijdag 8 mei 2026", html)
        self.assertIn("vrijdag 15 mei 2026", html)

    def test_zichtbare_sluiting_draagt_de_tekst_van_de_bakker(self) -> None:
        self._sluiting(zichtbaar=True, body="Wij zijn op familiebezoek in Friesland.")
        _subject, html = self._render()
        self.assertIn("Wij zijn op familiebezoek in Friesland.", html)

    def test_stille_sluiting_lekt_de_tekst_niet(self) -> None:
        """Misbruikscenario: een intern briefje mag nooit naar de klant."""
        self._sluiting(zichtbaar=False, body="Personeelsfeest, niet vertellen.")
        _subject, html = self._render()
        self.assertNotIn("Personeelsfeest", html)
        self.assertIn("We zijn die dag gesloten.", html)

    def test_body_wordt_geescaped(self) -> None:
        self._sluiting(zichtbaar=True, body="<script>alert(1)</script>")
        _subject, html = self._render()
        self.assertNotIn("<script>alert(1)</script>", html)
