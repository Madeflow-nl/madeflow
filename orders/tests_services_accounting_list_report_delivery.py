"""Het versturen in de nachtelijke melding: de schakelaartabel regel voor regel (ADR-0021)."""

from __future__ import annotations

from datetime import timedelta

from core.exceptions import AccountingSyncError
from orders.models import AccountingConfig, AccountingDelivery
from orders.services.accounting_delivery_state import waiting_entries
from orders.services.accounting_entries import record_entry
from orders.services.accounting_list_report import build_report
from orders.services.accounting_list_report_delivery import delivery_lines
from orders.services.accounting_sync import sync_daily_revenue
from orders.services.providers.contract import DeliveryNoAnswer, DeliveryNotSent, DeliveryRefused
from orders.tests_services_accounting_delivery_wiring import WiringBase


class DeliveryLinesTests(WiringBase):
    def _lines(self) -> list[str]:
        self.config.refresh_from_db()
        return delivery_lines(self.tenant, self.config)

    def _waiting_row(self, days_ago: int = 3) -> int:
        row = self._row(days_ago)
        record_entry(row)
        return int(row.pk)

    def test_alles_aangekomen_is_niets_te_melden(self) -> None:
        sync_daily_revenue(self._row())
        self.assertEqual(self._lines(), [])

    def test_niet_aangekomen_met_staat_en_reden(self) -> None:
        refused = self._refused(3)
        failed, unknown = self._row(4), self._row(5)
        self.plug.find_error = DeliveryNotSent("limiet bereikt")
        sync_daily_revenue(failed)
        self.plug.find_error = None
        self.plug.post_error = DeliveryNoAnswer("time-out")
        sync_daily_revenue(unknown)
        lines = "\n".join(self._lines())
        self.assertIn(f"Dagomzet {refused.pk} is niet aangekomen (geweigerd): Periode", lines)
        self.assertIn(f"Dagomzet {failed.pk} is niet aangekomen (mislukt): limiet", lines)
        self.assertIn(f"Dagomzet {unknown.pk} is niet aangekomen (onbekend): time-out", lines)

    def test_nog_niet_verstuurd_met_de_reden(self) -> None:
        source = self._waiting_row()
        self.assertEqual(
            self._lines(),
            [f"Dagomzet {source} is nog niet verstuurd: er is nog geen poging gedaan."],
        )
        self.plug.missing = ["Kies het dagboek voor de dagomzet."]
        self.assertIn("de inrichting is niet af (Kies het dagboek", self._lines()[0])

    def test_afgekeurde_boeking_staat_met_haar_eigen_reden_in_de_melding(self) -> None:
        source = self._waiting_row()
        self.plug.build_error = AccountingSyncError("Exact Online dagomzet sluit niet: 1 tegen 2.")
        self.assertEqual(
            self._lines(),
            [
                f"Dagomzet {source} is nog niet verstuurd: de boeking is afgekeurd "
                "(Exact Online dagomzet sluit niet: 1 tegen 2.)."
            ],
        )

    def test_de_rem_staat_als_reden_in_de_melding(self) -> None:
        row = self._row(4)
        self.plug.post_error = DeliveryRefused("Periode afgesloten")
        for _ in range(3):
            sync_daily_revenue(row, origin="button")
        source = self._waiting_row()
        self.assertIn(
            f"Dagomzet {source} is nog niet verstuurd: de rem staat erop", self._lines()[1]
        )

    def test_alleen_nullen_wordt_niet_gemeld(self) -> None:
        row = self._row()
        record_entry(row)
        row.accounting_sync_status = "out_of_scope"
        row.save(update_fields=["accounting_sync_status"])
        self.assertEqual(self._lines(), [])

    def test_handmatig_is_een_regel_met_het_aantal(self) -> None:
        self._waiting_row(3)
        self._refused(4)
        AccountingConfig.objects.filter(pk=self.config.pk).update(sync_frequency="off")
        self.assertEqual(self._lines(), ["Versturen staat op handmatig; 2 regels wachten."])

    def test_de_noodstop_is_een_regel_met_het_aantal(self) -> None:
        self._waiting_row()
        AccountingConfig.objects.filter(pk=self.config.pk).update(is_active=False)
        self.assertEqual(self._lines(), ["De koppeling staat uit; 1 regels wachten."])
        AccountingConfig.objects.filter(pk=self.config.pk).update(is_active=True)
        self.tenant.accounting_enabled = False
        self.tenant.save(update_fields=["accounting_enabled"])
        self.assertEqual(self._lines(), ["De koppeling staat uit; 1 regels wachten."])

    def test_uit_of_handmatig_zonder_wachtende_regels_meldt_niets(self) -> None:
        AccountingConfig.objects.filter(pk=self.config.pk).update(is_active=False)
        self.assertEqual(self._lines(), [])

    def test_poging_naar_een_plek_die_niet_meer_is_ingesteld(self) -> None:
        row = self._row()
        sync_daily_revenue(row)
        self.plug.administration = "300400"
        lines = self._lines()
        self.assertEqual(len(lines), 1)
        self.assertIn(f"Dagomzet {row.pk}: de laatste poging ging naar", lines[0])

    def test_lopende_poging_wordt_niet_gemeld(self) -> None:
        row = self._row()
        entry = record_entry(row).entry
        assert entry is not None
        AccountingDelivery.objects.create(
            tenant=self.tenant,
            entry=entry,
            provider="exact",
            administration="100200",
            journal="91",
            state="started",
            origin="night_run",
        )
        self.assertEqual(self._lines(), [])

    def test_wat_wacht_per_bron_met_de_staat(self) -> None:
        arrived, refused = self._row(3), self._refused(4)
        sync_daily_revenue(arrived)
        fresh = self._waiting_row(5)
        found = {source: state for source, (_entry, state) in waiting_entries(self.tenant).items()}
        self.assertEqual(found, {refused.pk: "refused", fresh: ""})

    def test_een_pakket_dat_niet_vanaf_de_lijst_verstuurt_meldt_niets(self) -> None:
        self._waiting_row()
        self.plug.capabilities = type(self.plug.capabilities)()
        self.assertEqual(self._lines(), [])

    def test_de_regels_staan_in_het_rapport_van_de_nacht(self) -> None:
        source = self._waiting_row()
        report = build_report(self.tenant, None, self.today + timedelta(days=0))
        assert report is not None
        self.assertTrue(any(f"Dagomzet {source} is nog niet verstuurd" in x for x in report.lines))
