"""Tests voor de alert 'bijbetaling ontvangen, wijziging niet doorgevoerd'.

Ontstaat als het opruimen van een verlopen bijbetaling ziet dat de klant betaald
heeft, maar de wijziging niet meer past (bestelling afgehaald, geannuleerd of dag
vol). De wijziging wordt teruggedraaid; deze melding zorgt dat de bakker het geld
niet mist (BakteamROOD okt 2026, koude blik ronde 2).
"""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone, translation

from alerts.models import Alert
from alerts.services import AlertService
from core.test_base import TwoTenantTestCase
from orders.models import Order

_ALERT_TYPE = "modification_not_applied"


class ModificationNotAppliedAlertTests(TwoTenantTestCase):
    def _order(self) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("12.00"),
        )

    def test_melding_noemt_bijbetaling_bedrag_en_order(self) -> None:
        order = self._order()

        AlertService.create_modification_not_applied_alert(order, amount=Decimal("3.50"))

        alert = Alert.objects.get(tenant=self.tenant, alert_type=_ALERT_TYPE)
        self.assertIn(order.order_number, alert.title)
        self.assertIn("Bijbetaling", alert.title)
        self.assertIn("3,50", alert.message)
        self.assertEqual(alert.related_object_id, order.pk)

    def test_statuswoord_blijft_nederlands_bij_frans_verzoek(self) -> None:
        order = self._order()
        with translation.override("nl"):
            nederlands = str(order.get_status_display())
        with translation.override("fr"):
            frans = str(order.get_status_display())
            AlertService.create_modification_not_applied_alert(order, amount=Decimal("3.50"))
            AlertService.create_payment_without_activation_alert(order, amount=Decimal("3.50"))

        self.assertNotEqual(nederlands, frans)
        for alert in Alert.objects.filter(tenant=self.tenant):
            self.assertIn(f"(status: {nederlands})", alert.message)

    def test_geen_stapel_bij_herhaling(self) -> None:
        order = self._order()

        AlertService.create_modification_not_applied_alert(order, amount=Decimal("3.50"))
        AlertService.create_modification_not_applied_alert(order, amount=Decimal("3.50"))

        self.assertEqual(
            Alert.objects.filter(tenant=self.tenant, alert_type=_ALERT_TYPE, is_read=False).count(),
            1,
        )

    def test_andere_bakkerij_ziet_niets(self) -> None:
        AlertService.create_modification_not_applied_alert(self._order(), amount=Decimal("3.50"))

        self.assertFalse(Alert.objects.filter(tenant=self.other_tenant).exists())
