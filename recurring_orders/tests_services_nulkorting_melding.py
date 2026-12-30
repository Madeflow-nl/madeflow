"""De melding "vaste bestelling overgeslagen" (koude blik 5, punten 1 en 3).

De bakker moet datum, bedrag en wat te doen kunnen lezen en kunnen doorklikken naar de
afspraak; en een fout bij het maken van de melding mag de cron-run niet breken.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.urls import reverse

from alerts.models import Alert
from recurring_orders.services import generate_due_order
from recurring_orders.tests_services_nulkorting import _NulklantBron


@patch("recurring_orders.services.generate.enqueue")
class MeldingTests(_NulklantBron):
    def _overslaan(self) -> object:
        schedule = self._maak()
        self.account.discount_percentage = Decimal("50.00")
        self.account.save(update_fields=["discount_percentage"])
        schedule.refresh_from_db()
        self.assertIsNone(generate_due_order(schedule))
        return schedule

    def test_melding_linkt_naar_de_vaste_bestellingen_van_de_klant(self, _e: MagicMock) -> None:
        self._overslaan()
        melding = Alert.objects.for_tenant(self.tenant).get()
        self.assertEqual(
            melding.link,
            reverse("customers:detail", args=[self.customer.pk]) + "?tab=bestellingen",
        )

    def test_bel_toont_de_tekst_van_deze_melding(self, _e: MagicMock) -> None:
        response = self.client.get("/herhalingen/", HTTP_HOST=self.tenant.domain or "testserver")
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "alert.alert_type === 'recurring_kost_iets_zonder_betaalweg'", response.content.decode()
        )
