"""COMMIT_6c: wisselen van pakket met een lopende boekingenlijst, zonder dubbele boeking.

De vorm van prod (26 nov 2026): een Moneybird-bakkerij met de lijst aan, dagen via het oude pad
in Moneybird geboekt, regels zonder poging. Daarna koppelt ze Exact op dezelfde instelling.
"""

from __future__ import annotations

from datetime import timedelta

from core.exceptions import AccountingSyncError
from orders.models import DailyRevenue
from orders.services.accounting_entries import record_entry
from orders.services.accounting_scope import (
    check_books_from,
    restore_books_from,
    set_books_from,
)
from orders.services.accounting_sync import sync_daily_revenue
from orders.services.providers.contract import Capabilities
from orders.tests_services_accounting_delivery_wiring import WiringBase


class SwitchBase(WiringBase):
    def setUp(self) -> None:
        super().setUp()
        # Zoals Exact en SnelStart: de ingangsdatum van de lijst is de startdatum.
        self.plug.capabilities = Capabilities(daily_revenue_from_list=True, list_from_start=True)
        self.old = self._row(days_ago=3)
        record_entry(self.old)
        self.old.mark_synced("mb-1", provider="moneybird")
        self.config.books_from = None
        self.config.save(update_fields=["books_from"])
        self.next_month = (self.today.replace(day=1) + timedelta(days=32)).replace(day=1)


class SwitchTests(SwitchBase):

    def test_koppelen_zet_de_startdatum_niet_terug_over_het_oude_pakket(self) -> None:
        restore_books_from(self.config)
        self.assertIsNone(self.config.books_from)

    def test_opnieuw_koppelen_van_hetzelfde_pakket_zet_hem_wel_terug(self) -> None:
        self.old.accounting_provider = "exact"
        self.old.save(update_fields=["accounting_provider"])
        restore_books_from(self.config)
        self.assertEqual(self.config.books_from, self.config.list_from)

    def test_startdatum_na_het_oude_pakket_mag_en_de_lijst_schuift_mee(self) -> None:
        with self.assertRaises(AccountingSyncError):
            check_books_from(self.config, self.config.list_from)
        set_books_from(self.config, self.next_month, actor=self.user)
        self.config.refresh_from_db()
        self.assertEqual((self.config.books_from, self.config.list_from), (self.next_month,) * 2)

    def test_startdatum_ligt_vast_zonder_ander_pakket(self) -> None:
        self.old.accounting_provider = "exact"
        self.old.save(update_fields=["accounting_provider"])
        with self.assertRaisesMessage(AccountingSyncError, "ligt vast"):
            check_books_from(self.config, self.next_month)

    def test_oude_dag_blijft_geboekt_in_moneybird_na_de_wissel(self) -> None:
        set_books_from(self.config, self.next_month, actor=self.user)
        sync_daily_revenue(self.old)
        self.old.refresh_from_db()
        self.assertEqual(
            (self.old.accounting_sync_status, self.old.accounting_provider), ("synced", "moneybird")
        )
        self.assertEqual(self.plug.calls, [])

    def test_dag_na_de_nieuwe_startdatum_gaat_naar_het_nieuwe_pakket(self) -> None:
        set_books_from(self.config, self.next_month, actor=self.user)
        new = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=self.next_month,
            total_incl_vat=self.old.total_incl_vat,
            ledger_vat_breakdown=self.old.ledger_vat_breakdown,
            payment_breakdown=self.old.payment_breakdown,
        )
        sync_daily_revenue(new)
        self.assertEqual(self._status(new), "synced")


class SwitchReportTests(SwitchBase):
    """Koude blik 6a-6c: een dag uit het oude pakket wacht niet en is niet te verklaren."""

    def setUp(self) -> None:
        super().setUp()
        set_books_from(self.config, self.next_month, actor=self.user)

    def test_oude_dag_wacht_niet_en_wordt_niet_aangeboden(self) -> None:
        from orders.services.accounting_catch_up import sync_waiting
        from orders.services.accounting_delivery_state import (
            in_other_package_sources,
            rows_to_deliver,
        )
        from orders.services.accounting_list_report_delivery import waiting_to_report

        self.assertEqual(in_other_package_sources(self.tenant, [self.old.pk]), {self.old.pk})
        self.assertEqual(rows_to_deliver(self.tenant, include_refused=True), [])
        self.assertNotIn(self.old.pk, waiting_to_report(self.tenant))
        self.assertEqual(sync_waiting(self.tenant)["offered"], 0)

    def test_oude_dag_is_niet_te_verklaren(self) -> None:
        from orders.services.accounting_delivery_declare import declare_arrived, declare_resend

        with self.assertRaisesMessage(AccountingSyncError, "ander pakket"):
            declare_arrived(self.tenant, self.old.pk, reference="X-1", name="Beheerder Een")
        with self.assertRaisesMessage(AccountingSyncError, "ander pakket"):
            declare_resend(self.tenant, self.old.pk, name="Beheerder Een")
        self.old.refresh_from_db()
        self.assertEqual(
            (self.old.accounting_provider, self.old.accounting_external_id), ("moneybird", "mb-1")
        )
