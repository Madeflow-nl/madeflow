"""Tests: de nachtelijke natelling van de lijst, de ene mail aan beheer en de stempel."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core import mail
from django.core.management import call_command
from django.test import override_settings

from core.test_base import MadeFlowTestCase
from orders.models import (
    AccountingConfig,
    AccountingDelivery,
    AccountingEntry,
    DailyRevenue,
    Order,
    OrderLine,
)
from orders.services import accounting_list_report as report
from orders.services.accounting_entries import capture_entries
from orders.services.daily_revenue import generate_daily_revenue
from orders.tests_services_accounting_recount import DAG, LAAG, _order

VANDAAG = DAG + timedelta(days=1)
SEND = "notifications.services.send_email"
AMS = ZoneInfo("Europe/Amsterdam")
UTC = ZoneInfo("UTC")


class _ReportBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", list_from=DAG
        )

    def _attempt(self, source: int) -> None:
        AccountingDelivery.objects.create(
            tenant=self.tenant,
            entry=AccountingEntry.objects.get(source=source),
            provider="exact",
            state="started",
            origin="night_run",
        )

    def _stamp(self) -> datetime | None:
        self.config.refresh_from_db()
        return self.config.list_chain_ran_at


class BuildReportTests(_ReportBase):
    def test_bakkerij_zonder_ingangsdatum_doet_niet_mee(self) -> None:
        AccountingConfig.objects.filter(pk=self.config.pk).update(list_from=None)
        self.assertIsNone(report.build_report(self.tenant, None, VANDAAG))

    def test_niets_aan_de_hand_geeft_een_leeg_rapport(self) -> None:
        _order(self.customer)
        generate_daily_revenue(self.tenant, DAG)
        found = report.build_report(self.tenant, capture_entries(self.tenant), VANDAAG)
        assert found is not None
        self.assertEqual(found.lines, [])

    def test_rapport_noemt_alles_wat_niet_klopt_zonder_namen(self) -> None:
        order = _order(self.customer)
        wrong = _order(self.customer)
        generate_daily_revenue(self.tenant, DAG)
        day_row = DailyRevenue.objects.get()
        cod = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=DAG,
            is_correction=True,
            total_incl_vat=Decimal("4.00"),
            ledger_vat_breakdown=[
                {"ledger_category": "8001", "rate": "0.09", "base": "3.67", "amount": "0.33"}
            ],
            payment_breakdown=[{"method": "tegoedbon", "amount": "4.00"}],
        )
        changed = DailyRevenue.objects.create(tenant=self.tenant, date=DAG, is_correction=True)
        gone = DailyRevenue.objects.create(tenant=self.tenant, date=DAG, is_correction=True)
        capture_entries(self.tenant)
        self._attempt(changed.pk)
        self._attempt(gone.pk)
        DailyRevenue.objects.filter(pk=changed.pk).update(
            total_incl_vat=Decimal("1.00"),
            ledger_vat_breakdown=[
                {"ledger_category": "8001", "rate": "0.09", "base": "1.00", "amount": "0.00"}
            ],
            payment_breakdown=[{"method": "mollie", "amount": "1.00"}],
        )
        DailyRevenue.objects.filter(pk=gone.pk).delete()
        OrderLine.objects.filter(order=order, tax_rate=LAAG).update(total_price=Decimal("2.83"))
        Order.objects.filter(pk=wrong.pk).update(status="cancelled")

        found = report.build_report(self.tenant, capture_entries(self.tenant), VANDAAG)
        assert found is not None
        text = "\n".join(found.lines)
        self.assertIn(f"Dagomzet {cod.pk} (omzetdag {DAG}) heeft geen regel: betaalwijze", text)
        self.assertIn(f"Dagomzet {changed.pk} is gewijzigd terwijl de bron vastligt", text)
        self.assertIn(f"Dagomzet {gone.pk} bestaat niet meer terwijl er een verzendpoging is", text)
        self.assertIn(f"{DAG} 9%: lijst ", text)
        self.assertIn(f"Bestelling {wrong.pk} (cancelled) hangt aan de dagomzet van {DAG}", text)
        self.assertNotIn(self.customer.name, report.report_text([found]))
        self.assertNotIn(f"Dagomzet {day_row.pk} ", text)


@override_settings(PLATFORM_DIGEST_EMAIL="beheer@example.com")
class SendAndStampTests(_ReportBase):
    def _report(self, *lines: str) -> report.TenantReport:
        return report.TenantReport(self.tenant.pk, self.tenant.slug, list(lines))

    def test_niets_te_melden_geen_mail_wel_een_stempel(self) -> None:
        with patch(SEND) as send:
            self.assertTrue(report.send_report_and_stamp([self._report()]))
        send.assert_not_called()
        self.assertIsNotNone(self._stamp())

    def test_verstuurde_mail_bevat_de_punten_en_zet_de_stempel(self) -> None:
        self.assertTrue(
            report.send_report_and_stamp([self._report("Dagomzet 7 heeft geen regel.")])
        )
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["beheer@example.com"])
        self.assertIn("1 punten bij 1 bakkerij", message.subject)
        self.assertIn("Dagomzet 7 heeft geen regel.", str(message.body))
        self.assertIsNotNone(self._stamp())

    def test_mislukte_mail_zet_geen_stempel(self) -> None:
        filled = [self._report("Dagomzet 7 heeft geen regel.")]
        with patch(SEND, return_value=False):
            self.assertFalse(report.send_report_and_stamp(filled))
        with patch(SEND, side_effect=RuntimeError("stuk")), self.assertLogs(report.logger, "ERROR"):
            self.assertFalse(report.send_report_and_stamp(filled))
        with override_settings(PLATFORM_DIGEST_EMAIL=""), self.assertLogs(report.logger, "ERROR"):
            self.assertFalse(report.send_report_and_stamp(filled))
        self.assertIsNone(self._stamp())

    def test_nachtrun_zet_de_stempel_en_een_mislukte_mail_niet(self) -> None:
        DailyRevenue.objects.create(tenant=self.tenant, date=DAG, total_incl_vat=Decimal("0.00"))
        out = StringIO()
        call_command(
            "generate_daily_revenue", "--tenant", self.tenant.slug, "--dry-run", stdout=out
        )
        self.assertIn("[DRY-RUN] melding boekingenlijst", out.getvalue())
        self.assertIn("heeft geen regel", out.getvalue())
        self.assertIsNone(self._stamp())

        _order(self.customer, daily_revenue=DailyRevenue.objects.get())
        with patch(SEND, return_value=False):
            call_command(
                "generate_daily_revenue", "--tenant", self.tenant.slug, stdout=out, stderr=out
            )
        self.assertIn("geen stempel gezet", out.getvalue())
        self.assertIsNone(self._stamp())

        Order.objects.all().update(daily_revenue=None, status="cancelled")
        call_command("generate_daily_revenue", "--tenant", self.tenant.slug, stdout=out)
        self.assertIsNotNone(self._stamp())
        self.assertEqual(mail.outbox, [])

    def test_mislukte_natelling_komt_in_de_mail(self) -> None:
        with (
            patch.object(report, "recount_list", side_effect=RuntimeError("stuk")),
            self.assertLogs("orders.management.commands.generate_daily_revenue", "ERROR"),
        ):
            call_command("generate_daily_revenue", "--tenant", self.tenant.slug, stdout=StringIO())
        self.assertIn("De natelling zelf is mislukt", str(mail.outbox[0].body))
        self.assertEqual(len(report.failed_report(self.tenant).lines), 1)


@override_settings(PLATFORM_DIGEST_EMAIL="beheer@example.com")
class ChainGuardTests(_ReportBase):
    def test_drie_uur_werkt_in_zomer_en_winter_en_voor_cron_op_lokale_tijd_en_utc(self) -> None:
        cases = [
            (datetime(2026, 1, 15, 22, 30, tzinfo=AMS), datetime(2026, 1, 15, 23, 20, tzinfo=AMS)),
            (datetime(2026, 7, 15, 22, 30, tzinfo=AMS), datetime(2026, 7, 15, 23, 20, tzinfo=AMS)),
            # Cron op UTC: in de winter valt 23:20 UTC lokaal na middernacht.
            (datetime(2026, 1, 15, 22, 30, tzinfo=UTC), datetime(2026, 1, 15, 23, 20, tzinfo=UTC)),
            (datetime(2026, 7, 15, 22, 30, tzinfo=UTC), datetime(2026, 7, 15, 23, 20, tzinfo=UTC)),
        ]
        for ran_at, now in cases:
            self.assertFalse(report.chain_is_stale(ran_at, now), (ran_at, now))
            self.assertTrue(report.chain_is_stale(ran_at - timedelta(days=1), now), (ran_at, now))
            self.assertEqual((now.astimezone(AMS) - ran_at.astimezone(AMS)).seconds, 3000)
        self.assertTrue(report.chain_is_stale(None, cases[0][1]))

    def test_oude_of_ontbrekende_stempel_gaat_naar_beheer(self) -> None:
        now = datetime(2026, 1, 15, 23, 20, tzinfo=AMS)
        self.assertEqual(report.report_stale_chains(now), [self.tenant.slug])
        self.assertIn("nachtketen niet afgemaakt", mail.outbox[0].subject)
        AccountingConfig.objects.filter(pk=self.config.pk).update(
            list_chain_ran_at=now - timedelta(minutes=50)
        )
        self.assertEqual(report.report_stale_chains(now), [])
        self.assertEqual(
            [c.pk for c in report.stale_chains(now + timedelta(hours=3))], [self.config.pk]
        )
        self.assertEqual(report.stale_chains(now + timedelta(hours=3), "andere-bakkerij"), [])
        AccountingConfig.objects.filter(pk=self.config.pk).update(list_from=None)
        self.assertEqual(report.report_stale_chains(now + timedelta(days=2)), [])
        self.assertEqual(len(mail.outbox), 1)

    def test_controle_van_2320_meldt_de_keten(self) -> None:
        out = StringIO()
        call_command("check_boeking_thuis", "--dry-run", stdout=out)
        self.assertIn(f"keten niet afgemaakt bij {self.tenant.slug}", out.getvalue())
        self.assertEqual(mail.outbox, [])
        call_command("check_boeking_thuis", stdout=out)
        self.assertEqual(len(mail.outbox), 1)
