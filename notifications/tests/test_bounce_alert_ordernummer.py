"""De melding noemt het nummer dat de bakker kent, niet de database-sleutel.

`log.order_id` is een interne primary key. Die stond letterlijk in de titel
("Email niet bezorgd - Klaar voor afhaal (bestelling #21101)"), een nummer dat
nergens in de backoffice of op een factuur terugkomt. De pushmail gebruikte wel
het echte ordernummer, dus dezelfde gebeurtenis droeg twee verschillende
nummers: onvindbaar en verwarrend.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from alerts.models import Alert
from core.test_base import MadeFlowTestCase
from notifications.models import EmailDeliveryLog
from notifications.webhook_service import create_bounce_alert
from orders.models import Order
from orders.models.invoice import Invoice


@patch("notifications.services.send_email", return_value=True)
class BounceAlertOrdernummerTests(MadeFlowTestCase):
    def _log(self, **kwargs: object) -> EmailDeliveryLog:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "event_type": EmailDeliveryLog.EventType.PERMANENT_FAIL,
            "recipient_email": "klant@example.com",
            "sender_domain": "mg.x.nl",
            "email_type": "ready_for_pickup",
            "mailgun_event_id": "ref-1",
            "error_code": "550",
            "error_message": "mailbox does not exist",
        }
        defaults.update(kwargs)
        return EmailDeliveryLog.objects.create(**defaults)

    def _title(self) -> str:
        return str(
            Alert.objects.filter(tenant=self.tenant, related_object_type="email").latest("id").title
        )

    def test_titel_toont_het_ordernummer(self, _send: MagicMock) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now().date(),
            total=Decimal("10.00"),
        )
        create_bounce_alert(self._log(order_id=order.pk))
        self.assertIn(order.order_number, self._title())
        self.assertNotIn(f"#{order.pk})", self._title())

    def test_titel_toont_het_factuurnummer(self, _send: MagicMock) -> None:
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="KRS-2026-0060",
            invoice_date=timezone.now().date(),
            due_date=timezone.now().date(),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("10.50"),
            total_incl_vat=Decimal("110.50"),
        )
        create_bounce_alert(self._log(email_type="invoice", invoice_id=invoice.pk))
        self.assertIn("KRS-2026-0060", self._title())

    def test_verwijderde_bestelling_valt_terug_op_de_sleutel(self, _send: MagicMock) -> None:
        # Liever een onvindbaar nummer dan een melding zonder enige verwijzing.
        create_bounce_alert(self._log(order_id=999999))
        self.assertIn("999999", self._title())
