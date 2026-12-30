"""Tests voor de bitcoin-node-uitval-alert (bitcoin_node_down).

Systeem-gestuurd patroon (SYSTEM_MANAGED_ALERT_TYPES): niet wegklikbaar
zolang de node down is, dedup op (tenant, type, is_read=False), sluit
vanzelf zodra de node weer gezond is. De checkout verbergt bitcoin al
fail-closed; deze alert maakt die stille degradatie zichtbaar in de bel.
"""

from __future__ import annotations

from alerts.models import Alert
from alerts.services import AlertService
from core.models import Tenant
from core.test_base import TwoTenantTestCase

_ALERT_TYPE = "bitcoin_node_down"


def _open_alerts(tenant: Tenant) -> int:
    return Alert.objects.filter(tenant=tenant, alert_type=_ALERT_TYPE, is_read=False).count()


class BitcoinNodeAlertTests(TwoTenantTestCase):
    """create_or_update_bitcoin_node_alert: aanmaken, dedup, sluiten, niet-dismissbaar."""

    def test_node_down_creates_alert(self) -> None:
        AlertService.create_or_update_bitcoin_node_alert(self.tenant, node_ok=False)
        self.assertEqual(_open_alerts(self.tenant), 1)
        alert = Alert.objects.get(tenant=self.tenant, alert_type=_ALERT_TYPE)
        self.assertIn("bitcoin", alert.title.lower())
        self.assertEqual(alert.link, "/settings/betalingen/")

    def test_repeated_down_updates_not_duplicates(self) -> None:
        AlertService.create_or_update_bitcoin_node_alert(self.tenant, node_ok=False)
        AlertService.create_or_update_bitcoin_node_alert(self.tenant, node_ok=False)
        self.assertEqual(_open_alerts(self.tenant), 1)

    def test_node_recovery_closes_alert(self) -> None:
        AlertService.create_or_update_bitcoin_node_alert(self.tenant, node_ok=False)
        AlertService.create_or_update_bitcoin_node_alert(self.tenant, node_ok=True)
        self.assertEqual(_open_alerts(self.tenant), 0)

    def test_node_ok_without_alert_is_noop(self) -> None:
        AlertService.create_or_update_bitcoin_node_alert(self.tenant, node_ok=True)
        self.assertEqual(Alert.objects.filter(tenant=self.tenant).count(), 0)

    def test_not_dismissible_while_down(self) -> None:
        """Wegklikken zou de uitval verbergen terwijl klanten niet kunnen betalen."""
        AlertService.create_or_update_bitcoin_node_alert(self.tenant, node_ok=False)
        alert = Alert.objects.get(tenant=self.tenant, alert_type=_ALERT_TYPE)
        self.assertFalse(AlertService.is_dismissible(_ALERT_TYPE))
        AlertService.mark_read(alert.pk, self.tenant)
        self.assertEqual(_open_alerts(self.tenant), 1)

    def test_tenant_isolation(self) -> None:
        AlertService.create_or_update_bitcoin_node_alert(self.tenant, node_ok=False)
        self.assertEqual(_open_alerts(self.other_tenant), 0)
