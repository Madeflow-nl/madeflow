"""COMMIT_6h: zonder gekozen startdatum valt er niets onder "zelf boeken" (koude blik over 6g).

Exact en SnelStart versturen pas met een startdatum. Daarvoor zette ontkoppelen de hele
dagomzet-historie op "zelf boeken", terwijl het pakket nog niets geboekt had.
"""

from __future__ import annotations

from orders.models import AccountingConfig
from orders.services.accounting_disconnect import disconnect, pending_summary
from orders.services.providers.contract import Capabilities
from orders.tests_services_accounting_disconnect import DisconnectBase


class ZonderStartdatumTests(DisconnectBase):
    def setUp(self) -> None:
        super().setUp()
        # Zoals Exact en SnelStart: de ingangsdatum van de lijst is de startdatum.
        self.plug.capabilities = Capabilities(
            daily_revenue_from_list=True, invoices=True, list_from_start=True
        )

    def test_exact_zonder_startdatum_boekte_niets_dus_niets_zelf_boeken(self) -> None:
        AccountingConfig.objects.filter(pk=self.config.pk).update(books_from=None)
        old = self._row(days_ago=200)
        summary = pending_summary(self.tenant)
        assert summary is not None
        self.assertEqual(summary.items, [])
        disconnect(self.tenant, self.user)
        self.assertEqual((self._status(old), self._status(self.day)), ("pending", "pending"))
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "pending")

    def test_ook_zonder_ingangsdatum(self) -> None:
        AccountingConfig.objects.filter(pk=self.config.pk).update(books_from=None, list_from=None)
        self._row(days_ago=200)
        disconnect(self.tenant, self.user)
        self.assertEqual(self._self_booked_rows(), [])

    def test_moneybird_zonder_startdatum_boekt_wel_alles(self) -> None:
        self._reconnect("moneybird")
        summary = pending_summary(self.tenant)
        assert summary is not None
        self.assertEqual([i.kind for i in summary.items], ["invoice", "day"])
