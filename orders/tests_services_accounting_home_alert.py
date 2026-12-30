"""Tests: de nachtelijke melding over bestellingen zonder boeking."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import patch

from django.core.management import call_command
from django.utils import timezone

from alerts.models import Alert
from alerts.services import AlertService
from core.models import Tenant
from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.services import accounting_home_alert as home_alert


class HomeAlertTestCase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.today = timezone.localdate()

    def _order(self, **extra: Any) -> Order:
        moment = timezone.now() - timedelta(days=3)
        fields: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "order_date": moment,
            "completed_at": moment,
            "total": Decimal("12.50"),
            "payment_method": "not_paid",
        }
        return Order.objects.create(**(fields | extra))

    def _open(self, alert_type: str, tenant: Tenant | None = None) -> Any:
        return Alert.objects.filter(
            tenant=tenant or self.tenant, alert_type=alert_type, is_read=False
        )


class ReportHomeFindingsTests(HomeAlertTestCase):
    def test_melding_ontstaat_werkt_bij_en_sluit(self) -> None:
        eerste = self._order()
        self.assertEqual(
            home_alert.report_home_findings(self.tenant, self.today), (1, Decimal("12.50"))
        )
        alert = self._open(home_alert.ALERT_MISSING).get()
        self.assertEqual(alert.title, "1 bestelling of factuur zonder boeking")
        self.assertEqual(alert.link, home_alert.LIST_URL)
        self.assertIn("€ 12,50", alert.message)

        tweede = self._order()
        home_alert.report_home_findings(self.tenant, self.today)
        alert = self._open(home_alert.ALERT_MISSING).get()
        self.assertEqual(alert.title, "2 bestellingen en facturen zonder boeking")

        Order.objects.filter(pk__in=[eerste.pk, tweede.pk]).update(payment_method="on_account")
        self.assertEqual(home_alert.report_home_findings(self.tenant, self.today)[0], 0)
        self.assertFalse(self._open(home_alert.ALERT_MISSING).exists())

    def _invoice(self) -> None:
        from orders.models import AccountingConfig, Invoice

        AccountingConfig.objects.get_or_create(
            tenant=self.tenant, defaults={"provider": "snelstart", "is_active": True}
        )
        Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="T-1",
            invoice_date=self.today - timedelta(days=5),
            due_date=self.today + timedelta(days=9),
            total_excl_vat=Decimal("9.17"),
            total_vat=Decimal("0.83"),
            sent_at=timezone.now(),
            accounting_sync_status="failed",
            total_incl_vat=Decimal("10.00"),
        )

    def _report(self) -> Alert:
        home_alert.report_home_findings(self.tenant, self.today)
        alert: Alert = self._open(home_alert.ALERT_MISSING).get()
        return alert

    def test_bestelling_vraagt_om_een_keuze(self) -> None:
        self._order()
        message = self._report().message
        self.assertIn("kies per bestelling hoe hij is afgerekend", message)
        self.assertNotIn("factuur waarom", message)

    def test_factuur_vraagt_geen_keuze_per_bestelling(self) -> None:
        self._invoice()
        alert = self._report()
        self.assertEqual(alert.title, "1 factuur zonder boeking")
        self.assertIn("waarom hij niet is geboekt", alert.message)
        self.assertNotIn("afgerekend", alert.message)
        self.assertEqual(alert.link, home_alert.LIST_URL)

    def test_kapotte_koppeling_zegt_eerst_opnieuw_koppelen(self) -> None:
        from orders.models import AccountingConfig
        from orders.services import accounting_connection_notice as notice

        self._invoice()
        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertFalse(notice.is_broken(self.tenant))
        notice.report_broken(config, notice.KEY_NOT_ACCEPTED)
        self.assertTrue(notice.is_broken(self.tenant))
        alert = self._report()
        self.assertEqual(alert.title, "1 factuur zonder boeking: koppel eerst opnieuw")
        self.assertIn("boekhouding", alert.link)
        self.assertNotIn("afgerekend", alert.message)

        # Staat er ook een bestelling die een keuze vraagt, dan blijft de link naar de lijst.
        self._order()
        alert = self._report()
        self.assertEqual(alert.title, "2 bestellingen en facturen zonder boeking")
        self.assertIn("koppel eerst opnieuw", alert.message)
        self.assertIn("kies per bestelling", alert.message)
        self.assertEqual(alert.link, home_alert.LIST_URL)

        # Werkt de koppeling weer, dan verdwijnt het advies bij de volgende controle.
        notice.close_broken(self.tenant)
        self.assertNotIn("koppel eerst opnieuw", self._report().message)

    def test_gelukte_controle_sluit_de_foutmelding(self) -> None:
        home_alert.report_check_failed(self.tenant)
        self.assertTrue(self._open(home_alert.ALERT_CHECK_FAILED).exists())
        home_alert.report_home_findings(self.tenant, self.today)
        self.assertFalse(self._open(home_alert.ALERT_CHECK_FAILED).exists())

    def test_meldingen_zijn_niet_weg_te_klikken(self) -> None:
        for alert_type in (home_alert.ALERT_MISSING, home_alert.ALERT_CHECK_FAILED):
            self.assertFalse(AlertService.is_dismissible(alert_type))


class CheckBoekingThuisCommandTests(HomeAlertTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.andere = Tenant.objects.create(name="Andere", slug="andere-thuis")
        self._order()
        self._order(tenant=self.andere)

    def _run(self, *args: str) -> str:
        out = StringIO()
        call_command("check_boeking_thuis", *args, stdout=out, stderr=StringIO())
        return out.getvalue()

    def test_elke_bakkerij_krijgt_haar_eigen_melding(self) -> None:
        self._run()
        self.assertEqual(self._open(home_alert.ALERT_MISSING).count(), 1)
        self.assertEqual(self._open(home_alert.ALERT_MISSING, self.andere).count(), 1)

    def test_proefrun_schrijft_niets(self) -> None:
        self.assertIn("1 zonder boeking", self._run("--dry-run"))
        self.assertFalse(Alert.objects.filter(alert_type=home_alert.ALERT_MISSING).exists())

    def test_fout_bij_de_ene_stopt_de_andere_niet_en_is_nooit_stil(self) -> None:
        echte = home_alert.report_home_findings

        def kapot(tenant: Tenant, today: Any) -> Any:
            if tenant.pk == self.tenant.pk:
                raise RuntimeError("stuk")
            return echte(tenant, today)

        with patch("orders.services.accounting_home_alert.report_home_findings", kapot):
            self._run()
        self.assertTrue(self._open(home_alert.ALERT_CHECK_FAILED).exists())
        self.assertFalse(self._open(home_alert.ALERT_MISSING).exists())
        self.assertTrue(self._open(home_alert.ALERT_MISSING, self.andere).exists())
