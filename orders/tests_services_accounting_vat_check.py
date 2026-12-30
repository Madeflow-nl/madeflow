"""Tests: de eindtoets (COMMIT_11a, ADR-0014).

(a) btw-rapport == verwachting per tarief, op de cent; (b) Ongecategoriseerd == 0.
HTTP gemockt op de rapport-reads; tijd bevroren.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.exceptions import AccountingSyncError
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import AccountingConfig, DailyRevenue, Invoice
from orders.services.accounting_vat_check import (
    expected_sales_tax,
    months_to_check,
    run_vat_check,
)

REPORTS = "orders.services.providers.moneybird_reports"
NINE = Decimal("0.09")


def _credentials(**extra: Any) -> dict[str, Any]:
    return {
        "administration_id": "adm",
        "ledger_accounts_mapping": {
            "8001": "acc-laag",
            "omzet_9": "acc-laag",
            "omzet_21": "acc-hoog",
        },
        "ledger_accounts": [
            {"id": "ongecat", "account_id": "81180.02", "name": "Ongecategoriseerde inkomsten"}
        ],
        **extra,
    }


class MonthsToCheckTests(TwoTenantTestCase):
    def test_nothing_before_the_cutover(self) -> None:
        self.assertEqual(months_to_check(date(2026, 9, 20)), [])

    def test_october_only_in_october(self) -> None:
        self.assertEqual(months_to_check(date(2026, 10, 15)), [date(2026, 10, 1)])

    def test_q4_blijft_in_beeld_in_januari(self) -> None:
        self.assertEqual(
            months_to_check(date(2027, 1, 20)),
            [date(2026, 10, 1), date(2026, 11, 1), date(2026, 12, 1), date(2027, 1, 1)],
        )


class VatCheckTests(FrozenTimeMixin, TwoTenantTestCase):
    FIXED_NOW = datetime(2026, 10, 15, 12, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials=_credentials()
        )
        # Dagomzet 1 okt: 3 x EUR 1,00 incl op 9% = één regel van 3,00 -> btw 0,25.
        DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 10, 1),
            total_incl_vat=Decimal("3.00"),
            vat_breakdown=[{"rate": "0.0900", "base": "2.75", "amount": "0.25"}],
            ledger_vat_breakdown=[
                {"ledger_category": "8001", "rate": "0.0900", "base": "2.75", "amount": "0.25"}
            ],
            accounting_sync_status="synced",
            accounting_document_type="external_invoice",
            accounting_external_id="ext-1",
        )
        # Correctie op 3 okt van een septemberdag (eigen boekdatum): -1,09 incl -> -0,09.
        DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 9, 28),
            booking_date=date(2026, 10, 3),
            is_correction=True,
            total_incl_vat=Decimal("-1.09"),
            vat_breakdown=[{"rate": "0.0900", "base": "-1.00", "amount": "-0.09"}],
            ledger_vat_breakdown=[
                {"ledger_category": "8001", "rate": "0.0900", "base": "-1.00", "amount": "-0.09"}
            ],
            accounting_sync_status="synced",
            accounting_document_type="external_invoice",
            accounting_external_id="ext-c",
        )
        # Factuur 5 okt: 21% op 10,00 excl.
        Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="KRS-2026-0300",
            invoice_date=date(2026, 10, 5),
            due_date=date(2026, 10, 19),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("2.10"),
            total_incl_vat=Decimal("12.10"),
            line_items=[
                {
                    "product_name": "Servet",
                    "tax_rate": "0.2100",
                    "line_total": "10.00",
                    "ledger_category": "8002",
                }
            ],
            vat_breakdown=[{"rate": "0.2100", "base": "10.00", "amount": "2.10"}],
            accounting_sync_status="synced",
        )
        # Memoriaal en andere tenant tellen nooit mee.
        DailyRevenue.objects.create(
            tenant=self.tenant, date=date(2026, 9, 30), total_incl_vat=Decimal("50.00"),
            vat_breakdown=[{"rate": "0.0900", "base": "45.87", "amount": "4.13"}],
            accounting_sync_status="synced", accounting_document_type="journal",
        )  # fmt: skip
        DailyRevenue.objects.create(
            tenant=self.other_tenant, date=date(2026, 10, 1), total_incl_vat=Decimal("99.00"),
            vat_breakdown=[{"rate": "0.0900", "base": "90.83", "amount": "8.17"}],
            ledger_vat_breakdown=[{"ledger_category": "8001", "rate": "0.0900", "base": "90.83", "amount": "8.17"}],
            accounting_sync_status="synced", accounting_document_type="external_invoice",
        )  # fmt: skip

    def test_expected_mirrors_what_was_sent(self) -> None:
        expected = expected_sales_tax(
            self.config, self.tenant, date(2026, 10, 1), date(2026, 10, 31)
        )
        self.assertEqual(expected, {NINE: Decimal("0.16"), Decimal("0.21"): Decimal("2.10")})

    @patch(f"{REPORTS}.fetch_revenue_by_ledger", return_value={"ongecat": Decimal("0")})
    @patch(f"{REPORTS}.fetch_sales_tax_by_rate")
    def test_matching_report_is_ok(self, mock_tax: MagicMock, _pl: MagicMock) -> None:
        mock_tax.return_value = {NINE: Decimal("0.16"), Decimal("0.21"): Decimal("2.10")}
        results = run_vat_check(self.config, date(2026, 10, 15))
        self.assertEqual(
            [(r.kind, r.status) for r in results], [("vat_report", "ok"), ("uncategorized", "ok")]
        )
        self.assertEqual(results[0].label, "btw-controle oktober 2026")

    @patch(f"{REPORTS}.fetch_revenue_by_ledger", return_value={"ongecat": Decimal("0")})
    @patch(f"{REPORTS}.fetch_sales_tax_by_rate")
    def test_one_cent_difference_is_a_finding(self, mock_tax: MagicMock, _pl: MagicMock) -> None:
        mock_tax.return_value = {NINE: Decimal("0.17"), Decimal("0.21"): Decimal("2.10")}
        vat = run_vat_check(self.config, date(2026, 10, 15))[0]
        self.assertEqual(vat.status, "amount_mismatch")
        self.assertIn("9%: rapport 0.17, verwacht 0.16", vat.detail)

    @patch(f"{REPORTS}.fetch_revenue_by_ledger", return_value={"ongecat": Decimal("12.34")})
    @patch(
        f"{REPORTS}.fetch_sales_tax_by_rate",
        return_value={NINE: Decimal("0.16"), Decimal("0.21"): Decimal("2.10")},
    )
    def test_uncategorized_revenue_is_a_finding(self, _tax: MagicMock, _pl: MagicMock) -> None:
        unc = run_vat_check(self.config, date(2026, 10, 15))[1]
        self.assertEqual((unc.status, unc.booked), ("amount_mismatch", Decimal("12.34")))
        self.assertEqual(unc.label, "ongecategoriseerde omzet oktober 2026")

    @patch(f"{REPORTS}.fetch_revenue_by_ledger", side_effect=AccountingSyncError("500"))
    @patch(f"{REPORTS}.fetch_sales_tax_by_rate", side_effect=AccountingSyncError("500"))
    def test_api_failure_is_unchecked_never_ok(self, _tax: MagicMock, _pl: MagicMock) -> None:
        self.assertEqual(
            {r.status for r in run_vat_check(self.config, date(2026, 10, 15))}, {"unchecked"}
        )

    @patch(f"{REPORTS}.fetch_sales_tax_by_rate", return_value={})
    def test_unknown_uncategorized_account_is_unchecked(self, _tax: MagicMock) -> None:
        self.config.credentials["ledger_accounts"] = []
        unc = run_vat_check(self.config, date(2026, 10, 15))[1]
        self.assertEqual(unc.status, "unchecked")

    @patch(f"{REPORTS}.fetch_sales_tax_by_rate")
    def test_non_moneybird_makes_no_calls(self, mock_tax: MagicMock) -> None:
        self.config.provider = "exact"
        self.assertEqual(run_vat_check(self.config, date(2026, 10, 15)), [])
        mock_tax.assert_not_called()


class VatFindingsAndAlertTests(FrozenTimeMixin, TwoTenantTestCase):
    """COMMIT_11b: opslag als finding, bestaand alarm, dry-run en tenant-isolatie."""

    FIXED_NOW = datetime(2026, 10, 15, 12, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        for tenant in (self.tenant, self.other_tenant):
            tenant.accounting_enabled = True
            tenant.save(update_fields=["accounting_enabled"])
            AccountingConfig.objects.create(
                tenant=tenant, provider="moneybird", is_active=True, credentials=_credentials()
            )

    def _mismatch(self, status: str = "amount_mismatch") -> list[Any]:
        from orders.services.accounting_vat_check import VatCheck

        return [
            VatCheck(
                "vat_report",
                date(2026, 10, 1),
                status,
                Decimal("0.16"),
                Decimal("0.17"),
                "9%: ...",
            ),
            VatCheck("uncategorized", date(2026, 10, 1), "ok", Decimal("0"), Decimal("0"), "ok"),
        ]

    def test_persist_upserts_per_kind_and_month(self) -> None:
        from orders.models import AccountingDriftFinding
        from orders.services.accounting_vat_check import persist_vat_findings

        persist_vat_findings(self.tenant, self._mismatch())
        persist_vat_findings(self.tenant, self._mismatch())
        rows = AccountingDriftFinding.objects.for_tenant(self.tenant).order_by("record_type")
        self.assertEqual([(r.record_type, r.record_id, r.status) for r in rows], [
            ("uncategorized", 202610, "ok"), ("vat_report", 202610, "amount_mismatch"),
        ])  # fmt: skip

    def _run_command(self, *args: str, status: str = "amount_mismatch") -> str:
        from io import StringIO

        from django.core.management import call_command

        from orders.services.accounting_drift import DriftRunResult

        out = StringIO()
        clean = DriftRunResult(provider="moneybird")
        with patch("orders.services.accounting_drift.check_daily_revenue_drift", return_value=clean), \
             patch("orders.services.accounting_drift.check_invoice_drift", return_value=clean), \
             patch("orders.services.accounting_vat_check.run_vat_check", side_effect=lambda cfg, today: self._mismatch(status) if cfg.tenant_id == self.tenant.pk else []):  # fmt: skip
            call_command("check_accounting_drift", *args, stdout=out)
        return out.getvalue()

    def test_eindtoets_afwijking_zet_het_bestaande_alarm(self) -> None:
        from alerts.models import Alert

        output = self._run_command()
        self.assertIn("btw-controle oktober 2026: amount_mismatch", output)
        alert = Alert.objects.get(
            tenant=self.tenant, alert_type="accounting_drift_detected", is_read=False
        )
        self.assertIn("btw-controle oktober 2026", alert.message)
        self.assertFalse(
            Alert.objects.filter(
                tenant=self.other_tenant, alert_type="accounting_drift_detected", is_read=False
            ).exists()
        )

    def test_dry_run_schrijft_niets(self) -> None:
        from orders.models import AccountingDriftFinding

        output = self._run_command("--dry-run")
        self.assertIn("[DRY-RUN]", output)
        self.assertFalse(AccountingDriftFinding.objects.for_tenant(self.tenant).exists())

    def test_dry_run_telt_memoriaal_en_niet_gecontroleerd(self) -> None:
        """Koude blik 15 okt ronde 3: de preview telt zoals de echte run."""
        for status in ("missing", "unchecked"):
            with self.subTest(status=status):
                self.assertIn("[DRY-RUN]", self._run_command("--dry-run", status=status))


class EindtoetsRateLimitTests(FrozenTimeMixin, TwoTenantTestCase):
    """Prod-bevinding 1 okt 2026: de eindtoets kreeg een 429 na de drift-sweep en het
    alarm noemde twee niet-uitgevoerde controles "boekingen die afwijken"."""

    FIXED_NOW = datetime(2026, 10, 1, 1, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials=_credentials()
        )

    def _unchecked(self) -> list[Any]:
        from orders.services.accounting_vat_check import VatCheck

        detail = "Niet gecontroleerd: Moneybird rate limit na retry (429)."
        return [
            VatCheck(kind, date(2026, 10, 1), "unchecked", None, None, detail)
            for kind in ("vat_report", "uncategorized")
        ]

    def _run(self, vat_results: list[Any]) -> MagicMock:
        from io import StringIO

        from django.core.management import call_command

        from orders.services.accounting_drift import DriftRunResult

        order = MagicMock()
        clean = DriftRunResult(provider="moneybird")
        order.vat.return_value = vat_results
        order.dagomzet.return_value = clean
        order.factuur.return_value = clean
        with patch("orders.services.accounting_drift.check_daily_revenue_drift", order.dagomzet), \
             patch("orders.services.accounting_drift.check_invoice_drift", order.factuur), \
             patch("orders.services.accounting_vat_check.run_vat_check", order.vat):  # fmt: skip
            call_command("check_accounting_drift", stdout=StringIO())
        return order

    def test_eindtoets_draait_voor_de_drift_sweep(self) -> None:
        order = self._run([])
        names = [c[0] for c in order.mock_calls if c[0] in ("vat", "dagomzet", "factuur")]
        self.assertEqual(names, ["vat", "dagomzet", "factuur"])

    def test_niet_gecontroleerd_heet_geen_afwijking(self) -> None:
        from alerts.models import Alert

        self._run(self._unchecked())
        alert = Alert.objects.get(
            tenant=self.tenant, alert_type="accounting_drift_detected", is_read=False
        )
        self.assertEqual(alert.title, "2 controles konden niet worden uitgevoerd")
        self.assertNotIn("wijk", alert.title)

    def test_telling_gesplitst_naar_soort(self) -> None:
        from orders.models import AccountingDriftFinding
        from orders.services.accounting_drift import summarize_drift_counts_from_findings
        from orders.services.accounting_vat_check import persist_vat_findings

        persist_vat_findings(self.tenant, self._unchecked())
        AccountingDriftFinding.objects.create(
            tenant=self.tenant, record_type="invoice", record_id=1, record_date=date(2026, 9, 1),
            label="factuur X", status="amount_mismatch", expected_total=Decimal("10.00"),
            booked_total=Decimal("10.01"), detail="", checked_at=timezone.now(),
        )  # fmt: skip
        summary = summarize_drift_counts_from_findings(self.tenant)
        self.assertEqual((summary.deviating, summary.unchecked), (1, 2))
        self.assertIn("factuur X", summary.message)
        self.assertEqual(summarize_drift_counts_from_findings(self.other_tenant).unchecked, 0)

    def test_titel_noemt_afwijking_en_gemiste_controle_apart(self) -> None:
        from alerts.models import Alert
        from alerts.services import AlertService

        AlertService.create_or_update_accounting_drift_alert(
            self.tenant, problem_count=2, unchecked_count=1, message="m"
        )
        alert = Alert.objects.get(tenant=self.tenant, alert_type="accounting_drift_detected")
        self.assertEqual(
            alert.title,
            "1 boeking wijkt af van de boekhouding, 1 controle kon niet worden uitgevoerd",
        )


class KoudeBlikFixTests(FrozenTimeMixin, TwoTenantTestCase):
    """Fixes na de koude blik: memoriaal na cutover, open maanden, fout = niet gecontroleerd, geen ack."""

    FIXED_NOW = datetime(2027, 1, 20, 12, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials=_credentials()
        )

    @patch(f"{REPORTS}.fetch_revenue_by_ledger", return_value={})
    @patch(f"{REPORTS}.fetch_sales_tax_by_rate", return_value={})
    def test_memoriaal_na_cutover_is_een_afwijking(self, _tax: MagicMock, _pl: MagicMock) -> None:
        DailyRevenue.objects.create(
            tenant=self.tenant, date=date(2027, 1, 2), total_incl_vat=Decimal("50.00"),
            accounting_sync_status="synced", accounting_document_type="journal",
        )  # fmt: skip
        january = [
            r for r in run_vat_check(self.config, date(2027, 1, 20)) if r.kind == "vat_report"
        ][-1]
        self.assertEqual(january.status, "missing")
        self.assertIn("als memoriaal geboekt na de omschakeling", january.detail)

    @patch(f"{REPORTS}.fetch_revenue_by_ledger", return_value={})
    @patch(f"{REPORTS}.fetch_sales_tax_by_rate", return_value={})
    def test_open_afwijking_buiten_venster_blijft_gecontroleerd(
        self, mock_tax: MagicMock, _pl: MagicMock
    ) -> None:
        from orders.models import AccountingDriftFinding

        AccountingDriftFinding.objects.create(
            tenant=self.tenant, record_type="vat_report", record_id=202610,
            record_date=date(2026, 10, 1), status="amount_mismatch", checked_at=timezone.now(),
        )  # fmt: skip
        run_vat_check(self.config, date(2027, 1, 20))
        periods = {c[0][1] for c in mock_tax.call_args_list}
        self.assertIn("202610", periods)

    @patch(f"{REPORTS}.fetch_revenue_by_ledger", return_value={})
    @patch(f"{REPORTS}.fetch_sales_tax_by_rate", return_value={})
    def test_niet_gecontroleerd_buiten_venster_wordt_herkeurd(
        self, mock_tax: MagicMock, _pl: MagicMock
    ) -> None:
        from orders.models import AccountingDriftFinding

        AccountingDriftFinding.objects.create(
            tenant=self.tenant, record_type="vat_report", record_id=202609, record_date=date(2026, 9, 1),
            status="unchecked", checked_at=timezone.now(),
        )  # fmt: skip
        run_vat_check(self.config, date(2027, 1, 20))
        self.assertIn("202609", {c[0][1] for c in mock_tax.call_args_list})

    def test_mislukte_controle_wist_geen_afwijking(self) -> None:
        from orders.models import AccountingDriftFinding
        from orders.services.accounting_vat_check import VatCheck, persist_vat_findings

        AccountingDriftFinding.objects.create(
            tenant=self.tenant, record_type="vat_report", record_id=202610, record_date=date(2026, 10, 1),
            status="amount_mismatch", detail="9%: rapport 0.17, verwacht 0.16.", checked_at=timezone.now(),
        )  # fmt: skip
        persist_vat_findings(
            self.tenant,
            [
                VatCheck(
                    "vat_report",
                    date(2026, 10, 1),
                    "unchecked",
                    None,
                    None,
                    "Niet gecontroleerd: 500",
                )
            ],
        )
        finding = AccountingDriftFinding.objects.get(tenant=self.tenant, record_id=202610)
        self.assertEqual(finding.status, "amount_mismatch")
        self.assertIn("Laatste controle mislukt", finding.detail)

    def test_mislukte_controle_na_verklaren_meldt_niet_gecontroleerd(self) -> None:
        """Koude blik 15 okt: een verklaarde maand mag niet stil blijven als de controle faalt."""
        from orders.models import AccountingDriftFinding
        from orders.services.accounting_drift import (
            finding_is_acked,
            summarize_drift_counts_from_findings,
        )
        from orders.services.accounting_vat_check import VatCheck, persist_vat_findings
        from orders.services.drift_ack import acknowledge_drift_finding

        finding = AccountingDriftFinding.objects.create(
            tenant=self.tenant, record_type="vat_report", record_id=202610, record_date=date(2026, 10, 1),
            status="amount_mismatch", expected_total=Decimal("554.15"), booked_total=Decimal("552.00"),
            detail="9%: rapport 552.0, verwacht 554.15.", checked_at=timezone.now(),
        )  # fmt: skip
        acknowledge_drift_finding(self.tenant, "vat_report", 202610, user=self.user)
        self.assertTrue(finding_is_acked(finding))

        persist_vat_findings(
            self.tenant,
            [VatCheck("vat_report", date(2026, 10, 1), "unchecked", None, None, "Niet gecontroleerd: 500")],
        )  # fmt: skip
        finding.refresh_from_db()
        self.assertEqual(finding.status, "unchecked")
        self.assertFalse(finding_is_acked(finding))
        summary = summarize_drift_counts_from_findings(self.tenant)
        self.assertEqual((summary.deviating, summary.unchecked), (0, 1))

    def test_memoriaal_in_verklaarde_maand_meldt_altijd(self) -> None:
        """Koude blik 15 okt ronde 2: een verklaring op het verschil mag een memoriaal niet dempen."""
        from orders.models import AccountingDriftFinding
        from orders.services.accounting_drift import summarize_drift_counts_from_findings
        from orders.services.accounting_vat_check import VatCheck, persist_vat_findings
        from orders.services.drift_ack import acknowledge_drift_finding

        AccountingDriftFinding.objects.create(
            tenant=self.tenant, record_type="vat_report", record_id=202610, record_date=date(2026, 10, 1),
            status="amount_mismatch", expected_total=Decimal("554.15"), booked_total=Decimal("552.00"),
            detail="9%: rapport 552.0, verwacht 554.15.", checked_at=timezone.now(),
        )  # fmt: skip
        acknowledge_drift_finding(self.tenant, "vat_report", 202610, user=self.user)

        memoriaal = "1 dagomzet-boeking(en) als memoriaal geboekt na de omschakeling; die staan niet in het btw-rapport; 9%: rapport 552.0, verwacht 554.15."
        persist_vat_findings(
            self.tenant,
            [VatCheck("vat_report", date(2026, 10, 1), "missing", Decimal("554.15"), Decimal("552.00"), memoriaal)],
        )  # fmt: skip
        summary = summarize_drift_counts_from_findings(self.tenant)
        self.assertEqual((summary.deviating, summary.unchecked), (1, 0))
        self.assertIn("als memoriaal geboekt", summary.message)
        self.assertNotIn("niet meer gevonden", summary.message)

        # Mislukt de controle daarna, dan blijft het memoriaal staan.
        persist_vat_findings(
            self.tenant,
            [VatCheck("vat_report", date(2026, 10, 1), "unchecked", None, None, "Niet gecontroleerd: 500")],
        )  # fmt: skip
        self.assertEqual(summarize_drift_counts_from_findings(self.tenant).deviating, 1)

    @patch(f"{REPORTS}.fetch_revenue_by_ledger", return_value={})
    @patch(f"{REPORTS}.fetch_sales_tax_by_rate", side_effect=ConnectionError("time-out"))
    def test_onverwachte_fout_wordt_niet_gecontroleerd(
        self, _tax: MagicMock, _pl: MagicMock
    ) -> None:
        results = run_vat_check(self.config, date(2027, 1, 20))
        self.assertTrue(all(r.status == "unchecked" for r in results if r.kind == "vat_report"))


class EindtoetsVerklarenPerBedragTests(TwoTenantTestCase):
    """Besluit 27 sep: een losse factuur in Moneybird mag per verschilbedrag verklaard worden."""

    def test_verklaren_dempt_alleen_dit_bedrag(self) -> None:
        from orders.forms import DriftAckForm
        from orders.models import AccountingDriftFinding
        from orders.services.accounting_drift import summarize_drift_from_findings

        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials=_credentials()
        )
        finding = AccountingDriftFinding.objects.create(
            tenant=self.tenant, record_type="vat_report", record_id=202610, record_date=date(2026, 10, 1),
            status="amount_mismatch", expected_total=Decimal("0.16"), booked_total=Decimal("21.16"),
            label="btw-controle oktober 2026", detail="21%: rapport 21.00, verwacht 0.", checked_at=timezone.now(),
        )  # fmt: skip
        self.assertTrue(
            DriftAckForm(
                {"record_type": "vat_report", "record_id": 202610}, tenant=self.tenant
            ).is_valid()
        )
        response = self.client.get("/orders/rapportage/boekhouding-controle/")
        self.assertContains(response, 'name="record_type" value="vat_report"')
        self.client.post(
            "/orders/rapportage/boekhouding-controle/",
            {"record_type": "vat_report", "record_id": 202610},
        )
        self.assertEqual(summarize_drift_from_findings(self.tenant)[0], 0)
        # Een ander bedrag later: meldt weer.
        AccountingDriftFinding.objects.filter(pk=finding.pk).update(booked_total=Decimal("30.00"))
        self.assertEqual(summarize_drift_from_findings(self.tenant)[0], 1)

    def test_scherm_toont_memoriaal_zonder_verklaar_knop(self) -> None:
        """Koude blik 15 okt ronde 2: memoriaal = missing, detailregel, geen "Dit klopt"."""
        from orders.models import AccountingDriftFinding

        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials=_credentials()
        )
        AccountingDriftFinding.objects.create(
            tenant=self.tenant, record_type="vat_report", record_id=202610, record_date=date(2026, 10, 1),
            status="missing", expected_total=Decimal("554.15"), booked_total=Decimal("552.00"),
            label="btw-controle oktober 2026", checked_at=timezone.now(),
            detail="1 dagomzet-boeking(en) als memoriaal geboekt na de omschakeling; die staan niet in het btw-rapport.",
        )  # fmt: skip
        response = self.client.get("/orders/rapportage/boekhouding-controle/")
        self.assertContains(response, "als memoriaal geboekt")
        self.assertNotContains(response, "Niet meer gevonden in de boekhouding")
        self.assertNotContains(response, 'name="record_type" value="vat_report"')

    def test_verklaring_blijft_staan_als_het_maandtotaal_groeit(self) -> None:
        """Prod okt 2026: een losse creditnota geeft elke nacht -2,15, het totaal groeit."""
        from orders.models import AccountingDriftFinding
        from orders.services.accounting_drift import summarize_drift_from_findings
        from orders.services.drift_ack import acknowledge_drift_finding

        # Telt alleen bij een Moneybird-koppeling (koude blik 6h).
        AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird", is_active=True)
        finding = AccountingDriftFinding.objects.create(
            tenant=self.tenant, record_type="vat_report", record_id=202610, record_date=date(2026, 10, 1),
            status="amount_mismatch", expected_total=Decimal("131.09"), booked_total=Decimal("128.94"),
            label="btw-controle oktober 2026", detail="9%: rapport 128.94, verwacht 131.09.", checked_at=timezone.now(),
        )  # fmt: skip
        acknowledge_drift_finding(self.tenant, "vat_report", 202610, user=self.user)
        self.assertEqual(summarize_drift_from_findings(self.tenant)[0], 0)

        # Tien nachten later: meer omzet, zelfde verschil. Blijft stil.
        AccountingDriftFinding.objects.filter(pk=finding.pk).update(
            expected_total=Decimal("554.15"), booked_total=Decimal("552.00")
        )
        self.assertEqual(summarize_drift_from_findings(self.tenant)[0], 0)

        # Een tweede onverklaard verschil erbij: meldt weer.
        AccountingDriftFinding.objects.filter(pk=finding.pk).update(booked_total=Decimal("550.00"))
        self.assertEqual(summarize_drift_from_findings(self.tenant)[0], 1)


class SentVatSnapshotTests(TwoTenantTestCase):
    """Koude blik 2, punt 1: de eindtoets gebruikt wat er verstuurd is, niet de huidige koppeling."""

    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials=_credentials(
                ledger_accounts_mapping={"8001": "acc-laag", "8002": "acc-hoog"}
            ),
        )
        self.day = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 10, 1),
            total_incl_vat=Decimal("2.00"),
            vat_breakdown=[{"rate": "0.0900", "base": "1.84", "amount": "0.16"}],
            ledger_vat_breakdown=[
                {"ledger_category": "8001", "rate": "0.0900", "base": "0.92", "amount": "0.08"},
                {"ledger_category": "8002", "rate": "0.0900", "base": "0.92", "amount": "0.08"},
            ],
            accounting_sync_status="synced",
            accounting_document_type="external_invoice",
        )

    def test_snapshot_bij_versturen_per_regel(self) -> None:
        from orders.services.accounting_sent_vat import daily_revenue_sent_vat

        # Per categorie: twee regels van 1,00 -> 0,08 + 0,08.
        self.assertEqual(
            daily_revenue_sent_vat(self.config, self.day.to_export_dict()), {"0.09": "0.16"}
        )

    def test_later_omzet_per_tarief_aanzetten_verandert_de_verwachting_niet(self) -> None:
        from orders.services.accounting_sent_vat import daily_revenue_sent_vat, record_sent_vat

        record_sent_vat(self.day, daily_revenue_sent_vat, self.config, self.day.to_export_dict())
        self.config.credentials["ledger_accounts_mapping"]["omzet_9"] = "acc-laag"  # O7 na de push
        expected = expected_sales_tax(
            self.config, self.tenant, date(2026, 10, 1), date(2026, 10, 31)
        )
        self.assertEqual(expected, {NINE: Decimal("0.16")})  # herberekend zou 0,17 zijn

    def test_zonder_snapshot_terugval_op_herberekenen(self) -> None:
        expected = expected_sales_tax(
            self.config, self.tenant, date(2026, 10, 1), date(2026, 10, 31)
        )
        self.assertEqual(expected, {NINE: Decimal("0.16")})


class InvoiceSentVatTests(TwoTenantTestCase):
    def test_zonder_mapping_een_regel_per_tarief(self) -> None:
        from orders.services.accounting_sent_vat import invoice_sent_vat

        config = AccountingConfig(tenant=self.tenant, provider="moneybird", credentials={})
        export = {"vat_breakdown": [{"rate": "0.0900", "base": "100.00", "amount": "9.00"}]}
        self.assertEqual(invoice_sent_vat(config, export), {"0.09": "9.00"})

    def test_met_mapping_per_regel_zoals_verstuurd(self) -> None:
        from orders.services.accounting_sent_vat import invoice_sent_vat

        config = AccountingConfig(
            tenant=self.tenant, provider="moneybird",
            credentials={"ledger_accounts_mapping": {"8001": "a", "8002": "b"}},
        )  # fmt: skip
        export = {
            "line_items": [
                {"ledger_category": "8001", "tax_rate": "0.0900", "line_total": "0.92"},
                {"ledger_category": "8002", "tax_rate": "0.0900", "line_total": "0.92"},
            ],
            "vat_breakdown": [{"rate": "0.0900", "base": "1.84", "amount": "0.16"}],
        }
        self.assertEqual(invoice_sent_vat(config, export), {"0.09": "0.16"})
