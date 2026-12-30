"""Reserveer direct: een afgebroken betaling geeft geen mail en geen herinnering.

Keuze van de productowner 15 nov 2026: alles gebeurt op het scherm; het brood is na de
vastlegtijd vanzelf weer vrij. Gewone webshoporders houden hun mails.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from notifications.management.commands.send_order_reminders import Command
from orders.models import Order
from orders.models.order import OrderCreatedVia
from orders.services.order_status import OrderStatusService


class ReserveringZonderMailTests(FrozenTimeMixin, MadeFlowTestCase):
    def _order(self, created_via: str) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("5.50"),
            pickup_date=timezone.localdate(),
            created_via=created_via,
        )

    def _mislukt(self, order: Order) -> mock.MagicMock:
        with mock.patch("orders.services._order_status_email.enqueue_payment_failed") as mail:
            OrderStatusService().transition(order, "failed", via="webhook")
        return mail

    def test_mislukte_reservering_krijgt_geen_mail(self) -> None:
        self._mislukt(self._order(OrderCreatedVia.VANDAAG_RESERVERING)).assert_not_called()

    def test_mislukte_webshoporder_krijgt_wel_een_mail(self) -> None:
        self._mislukt(self._order(OrderCreatedVia.WEBSHOP)).assert_called_once()

    def test_herinneringen_slaan_reserveringen_over(self) -> None:
        reservering = self._order(OrderCreatedVia.VANDAAG_RESERVERING)
        webshop = self._order(OrderCreatedVia.WEBSHOP)
        lang_geleden = timezone.now() - timedelta(days=2)
        Order.objects.filter(pk__in=[reservering.pk, webshop.pk]).update(
            created_at=lang_geleden, payment_failed_at=lang_geleden
        )
        nu = timezone.now()
        commando = Command()
        betaal = set(commando._get_payment_reminder_orders(nu, self.tenant))
        checkout = set(commando._get_checkout_reminder_orders(nu, self.tenant))
        self.assertNotIn(reservering, betaal | checkout)
        self.assertIn(webshop, betaal)
        self.assertIn(webshop, checkout)

    def test_opruimen_na_dagen_stuurt_geen_annuleringsmail(self) -> None:
        # Koude blik 15 nov, bevinding 6.
        from io import StringIO

        from django.core.management import call_command

        reservering = self._order(OrderCreatedVia.VANDAAG_RESERVERING)
        Order.objects.filter(pk=reservering.pk).update(
            created_at=timezone.now() - timedelta(days=10)
        )
        with mock.patch("orders.services._order_status_email.enqueue_order_cancelled") as mail:
            call_command("cancel_expired_orders", stdout=StringIO())
        reservering.refresh_from_db()
        self.assertEqual(reservering.status, "cancelled")
        mail.assert_not_called()
