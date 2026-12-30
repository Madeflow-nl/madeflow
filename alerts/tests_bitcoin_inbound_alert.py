"""Tests voor de waarschuwing dat de Lightning-ontvangstruimte opraakt.

Waarom deze melding bestaat: een Lightning-kanaal kan maar zoveel ontvangen. Zit
het vol, dan valt de bitcoin-knop stil met een klant aan de toonbank. De
waarschuwing komt daarvóór, zodat de bakker ruimte kan vrijmaken.

Belangrijk gedrag: zonder meting gebeurt er niets, en een bestaande melding
blijft dan staan. Anders zou een node-storing de waarschuwing stilletjes
opruimen terwijl de ruimte nog steeds op is.
"""

from __future__ import annotations

from decimal import Decimal

from alerts.models import Alert
from alerts.services import BITCOIN_INBOUND_THRESHOLD_EUR, AlertService
from core.test_base import MadeFlowTestCase

_TYPE = "bitcoin_inbound_low"


class BitcoinInboundAlertTests(MadeFlowTestCase):
    """Aanmaken, bijwerken, sluiten."""

    def _open(self) -> Alert | None:
        return Alert.objects.filter(tenant=self.tenant, alert_type=_TYPE, is_read=False).first()

    def test_onder_de_drempel_maakt_melding(self) -> None:
        AlertService.create_or_update_bitcoin_inbound_alert(
            self.tenant, remaining_eur=Decimal("180")
        )

        alert = self._open()
        self.assertIsNotNone(alert)
        assert alert is not None
        # Bedrag in de tekst, zodat de bakker weet hoeveel speling hij nog heeft.
        self.assertIn("180", alert.message)
        self.assertIn("bitcoin", alert.message.lower())

    def test_boven_de_drempel_maakt_geen_melding(self) -> None:
        AlertService.create_or_update_bitcoin_inbound_alert(
            self.tenant, remaining_eur=BITCOIN_INBOUND_THRESHOLD_EUR + Decimal("1")
        )

        self.assertIsNone(self._open())

    def test_tweede_sweep_maakt_geen_tweede_melding(self) -> None:
        AlertService.create_or_update_bitcoin_inbound_alert(
            self.tenant, remaining_eur=Decimal("180")
        )
        AlertService.create_or_update_bitcoin_inbound_alert(
            self.tenant, remaining_eur=Decimal("120")
        )

        self.assertEqual(
            Alert.objects.filter(tenant=self.tenant, alert_type=_TYPE, is_read=False).count(), 1
        )
        alert = self._open()
        assert alert is not None
        # Wel bijgewerkt naar de nieuwe stand.
        self.assertIn("120", alert.message)

    def test_ruimte_terug_sluit_de_melding(self) -> None:
        AlertService.create_or_update_bitcoin_inbound_alert(
            self.tenant, remaining_eur=Decimal("180")
        )
        AlertService.create_or_update_bitcoin_inbound_alert(
            self.tenant, remaining_eur=Decimal("900")
        )

        self.assertIsNone(self._open())


class BitcoinInboundAlertNoMeasurementTests(MadeFlowTestCase):
    """Geen meting is geen nieuws: niets aanmaken, niets opruimen."""

    def _open(self) -> Alert | None:
        return Alert.objects.filter(tenant=self.tenant, alert_type=_TYPE, is_read=False).first()

    def test_zonder_meting_geen_melding(self) -> None:
        AlertService.create_or_update_bitcoin_inbound_alert(self.tenant, remaining_eur=None)

        self.assertIsNone(self._open())

    def test_zonder_meting_blijft_bestaande_melding_staan(self) -> None:
        AlertService.create_or_update_bitcoin_inbound_alert(
            self.tenant, remaining_eur=Decimal("180")
        )

        AlertService.create_or_update_bitcoin_inbound_alert(self.tenant, remaining_eur=None)

        # Een node-storing mag de waarschuwing niet stilletjes opruimen.
        self.assertIsNotNone(self._open())


class BitcoinInboundAlertTenantIsolationTests(MadeFlowTestCase):
    """Een melding hoort bij één bakker."""

    def test_melding_landt_alleen_bij_de_eigen_tenant(self) -> None:
        from core.models import Tenant

        other = Tenant.objects.create(name="Andere bakker", slug="andere-bakker")

        AlertService.create_or_update_bitcoin_inbound_alert(
            self.tenant, remaining_eur=Decimal("180")
        )

        self.assertEqual(Alert.objects.filter(tenant=self.tenant, alert_type=_TYPE).count(), 1)
        self.assertEqual(Alert.objects.filter(tenant=other, alert_type=_TYPE).count(), 0)
