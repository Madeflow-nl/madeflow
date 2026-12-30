"""Tests: de thuis-telling vindt wat buiten dagomzet en factuur valt, en niets anders."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.utils import timezone

from core.test_base import INTERNE_CHECKOUT, MadeFlowTestCase
from orders.models import AccountingConfig, DailyRevenue, Invoice, Order
from orders.services import accounting_home_check as check
from payments.models import Payment

DAG = date(2026, 3, 15)


class HomeCheckTestCase(MadeFlowTestCase):
    def _order(self, payment_method: str = "not_paid", **extra: Any) -> Order:
        moment = timezone.make_aware(datetime.combine(DAG, datetime.min.time()))
        fields: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "order_date": moment,
            "completed_at": moment,
            "total": Decimal("12.50"),
            "total_tax": Decimal("1.03"),
            "payment_method": payment_method,
        }
        return Order.objects.create(**(fields | extra))

    def _pay(self, order: Order, method: str = "pointofsale", **extra: Any) -> Payment:
        fields: dict[str, Any] = {
            "order": order,
            "status": "paid",
            "amount": order.total,
            "method": method,
            "paid_at": timezone.now(),
        }
        return Payment.objects.create(**(fields | extra))

    def _invoice(self, **extra: Any) -> Invoice:
        fields: dict[str, Any] = {
            "tenant": self.tenant,
            "invoice_number": f"T-{Invoice.objects.count() + 1}",
            "invoice_date": DAG,
            "due_date": DAG,
            "total_excl_vat": Decimal("11.47"),
            "total_vat": Decimal("1.03"),
            "total_incl_vat": Decimal("12.50"),
        }
        return Invoice.objects.create(**(fields | extra))

    def _keys(self, queryset: Any) -> set[int]:
        return set(queryset.values_list("pk", flat=True))


class PaidWithoutHomeTests(HomeCheckTestCase):
    def test_niet_betaald_met_pinbetaling_telt(self) -> None:
        order = self._order("not_paid")
        self._pay(order)
        self.assertEqual(self._keys(check.paid_without_home(self.tenant)), {order.pk})

    def test_lege_betaalwijze_met_betaling_telt(self) -> None:
        order = self._order("")
        self._pay(order, "ideal")
        self.assertEqual(self._keys(check.paid_without_home(self.tenant)), {order.pk})

    def test_zonder_betaling_telt_hier_niet(self) -> None:
        self._order("not_paid")
        self.assertFalse(check.paid_without_home(self.tenant).exists())

    def test_openstaande_betaling_telt_niet(self) -> None:
        self._pay(self._order("not_paid"), status="pending")
        self.assertFalse(check.paid_without_home(self.tenant).exists())

    def test_bijbetaling_op_wijziging_telt_niet(self) -> None:
        self._pay(self._order("not_paid"), purpose=Payment.PURPOSE_MODIFICATION)
        self.assertFalse(check.paid_without_home(self.tenant).exists())

    def test_op_rekening_met_betaling_blijft_buiten(self) -> None:
        self._pay(self._order("on_account"))
        self.assertFalse(check.paid_without_home(self.tenant).exists())

    def test_met_factuur_of_dagomzet_blijft_buiten(self) -> None:
        self._pay(self._order("not_paid", invoice=self._invoice()))
        dagomzet = DailyRevenue.objects.create(
            tenant=self.tenant, date=DAG, order_count=1, total_incl_vat=Decimal("12.50")
        )
        self._pay(self._order("not_paid", daily_revenue=dagomzet))
        self.assertFalse(check.paid_without_home(self.tenant).exists())

    def test_kind_van_betaalde_splitsing_en_terugbetaald_blijven_buiten(self) -> None:
        self._pay(self._order("not_paid", paid_via_split_parent=True))
        self._pay(self._order("not_paid", refunded_at=timezone.now()))
        self.assertFalse(check.paid_without_home(self.tenant).exists())

    def test_vanaf_datum_sluit_oudere_bestellingen_uit(self) -> None:
        self._pay(self._order("not_paid"))
        self.assertFalse(check.paid_without_home(self.tenant, date(2026, 4, 1)).exists())
        self.assertTrue(check.paid_without_home(self.tenant, DAG).exists())


class CompletedWithoutSettlementTests(HomeCheckTestCase):
    def test_afgerond_zonder_betaling_telt(self) -> None:
        order = self._order("not_paid")
        self.assertEqual(self._keys(check.completed_without_settlement(self.tenant)), {order.pk})

    def test_geen_omzet_met_reden_is_een_thuis(self) -> None:
        from orders.models import OrderNoRevenue

        order = self._order("not_paid")
        OrderNoRevenue.objects.create(tenant=self.tenant, order=order, reason_label="Gift")
        self.assertFalse(check.completed_without_settlement(self.tenant).exists())

    def test_buren_tellen_niet(self) -> None:
        self._pay(self._order("not_paid"))
        self._order("not_paid", total=Decimal("0.00"))
        self._order("not_paid", status="processing")
        self._order("cod")
        self._order("on_account")
        self.assertFalse(check.completed_without_settlement(self.tenant).exists())


class InvoiceAndCorrectionTests(HomeCheckTestCase):
    def test_betaalde_factuur_die_niet_geboekt_is_telt(self) -> None:
        betaald = self._invoice(is_paid=True)
        verstuurd = self._invoice(sent_at=timezone.now(), accounting_sync_status="pending")
        self._invoice()
        self._invoice(is_paid=True, accounting_sync_status="synced")
        self.assertEqual(
            self._keys(check.invoices_not_booked(self.tenant)), {betaald.pk, verstuurd.pk}
        )

    def test_kind_van_betaalde_splitsing_met_factuur_telt(self) -> None:
        kind = self._order("mollie", paid_via_split_parent=True, invoice=self._invoice())
        self._order("mollie", paid_via_split_parent=True)
        self.assertEqual(self._keys(check.split_children_with_invoice(self.tenant)), {kind.pk})

    def _min(self, order: Order) -> DailyRevenue:
        return DailyRevenue.objects.create(
            tenant=self.tenant,
            date=DAG,
            is_correction=True,
            correction_order=order,
            order_count=1,
            total_incl_vat=Decimal("-12.50"),
        )

    def test_min_zonder_geboekte_factuur_telt(self) -> None:
        zonder = self._min(self._order("mollie"))
        niet_geboekt = self._min(self._order("mollie", invoice=self._invoice()))
        self._min(self._order("mollie", invoice=self._invoice(accounting_sync_status="synced")))
        self._min(self._order("mollie", status="cancelled"))
        self.assertEqual(
            self._keys(check.minus_without_plus(self.tenant)), {zonder.pk, niet_geboekt.pk}
        )


class FindingsTests(HomeCheckTestCase):
    def test_zonder_koppeling_alleen_de_tellingen_over_bestellingen(self) -> None:
        keys = [f.key for f in check.findings(self.tenant)]
        self.assertEqual(
            keys, ["paid_without_home", "completed_without_settlement", "split_child_with_invoice"]
        )

    def test_alleen_een_actieve_koppeling_telt(self) -> None:
        config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=False
        )
        self.assertFalse(check.has_active_accounting(self.tenant))
        config.is_active = True
        config.save(update_fields=["is_active"])
        self.assertTrue(check.has_active_accounting(self.tenant))

    def test_met_koppeling_ook_factuur_en_correctie(self) -> None:
        AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird", is_active=True)
        order = self._order("not_paid")
        self._pay(order)
        by_key = {f.key: f for f in check.findings(self.tenant)}
        self.assertIn("invoice_not_booked", by_key)
        self.assertIn("minus_without_plus", by_key)
        self.assertEqual(by_key["paid_without_home"].count(), 1)
        self.assertEqual(by_key["paid_without_home"].total(), Decimal("12.50"))
        self.assertEqual(by_key["completed_without_settlement"].total(), Decimal("0"))


class DueFindingsTests(HomeCheckTestCase):
    def _by_key(self, today: date) -> dict[str, check.Finding]:
        return {f.key: f for f in check.due_findings(self.tenant, today)}

    def test_bestelling_van_vandaag_is_nog_niet_te_laat(self) -> None:
        self._pay(self._order("not_paid"))
        self.assertEqual(self._by_key(DAG)["paid_without_home"].count(), 0)
        self.assertEqual(self._by_key(DAG + timedelta(days=1))["paid_without_home"].count(), 1)

    def test_factuur_wacht_de_ingestelde_frequentie_af(self) -> None:
        config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, sync_frequency="weekly"
        )
        self._invoice(is_paid=True, accounting_sync_status="pending")
        week = DAG + timedelta(days=7)
        self.assertEqual(self._by_key(week)["invoice_not_booked"].count(), 0)
        self.assertEqual(self._by_key(week + timedelta(days=1))["invoice_not_booked"].count(), 1)
        config.sync_frequency = "per_invoice"
        config.save(update_fields=["sync_frequency"])
        self.assertEqual(self._by_key(DAG + timedelta(days=1))["invoice_not_booked"].count(), 1)

    def test_handmatig_boeken_laat_de_factuurtellingen_weg(self) -> None:
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, sync_frequency="off"
        )
        self._invoice(is_paid=True, accounting_sync_status="pending")
        self.assertNotIn("invoice_not_booked", self._by_key(DAG + timedelta(days=60)))
        self.assertEqual(check.invoice_grace_days(self.tenant), None)


class DagomzetVandaagTests(HomeCheckTestCase):
    """De controle neemt hetzelfde "gisteren" als de dagomzet-nachtrun (KRS-2026-3361)."""

    def _utc(self, year: int, month: int, day: int, hour: int, minute: int) -> datetime:
        return datetime(year, month, day, hour, minute, tzinfo=UTC)

    def test_winter_controle_na_middernacht_houdt_de_dag_van_de_run(self) -> None:
        # 25 dec 23:20 UTC = 26 dec 00:20 lokaal; de dagomzet van 23:30 boekte t/m 24 dec.
        self.assertEqual(
            check.dagomzet_vandaag(self._utc(2026, 12, 25, 23, 20)), date(2026, 12, 25)
        )

    def test_zomer_run_na_middernacht_geldt_voor_de_nieuwe_dag(self) -> None:
        # 25 jun 23:20 UTC = 26 jun 01:20 lokaal; de dagomzet van 00:30 boekte t/m 25 jun.
        self.assertEqual(check.dagomzet_vandaag(self._utc(2026, 6, 25, 23, 20)), date(2026, 6, 26))

    def test_overdag_telt_de_run_van_vannacht(self) -> None:
        self.assertEqual(check.dagomzet_vandaag(self._utc(2026, 12, 26, 9, 0)), date(2026, 12, 25))
        self.assertEqual(
            check.dagomzet_vandaag(self._utc(2026, 12, 26, 22, 29)), date(2026, 12, 25)
        )
        self.assertEqual(
            check.dagomzet_vandaag(self._utc(2026, 12, 26, 22, 30)), date(2026, 12, 26)
        )

    def test_kassabetaling_van_vandaag_is_na_middernacht_in_de_winter_niet_te_laat(self) -> None:
        dag = date(2026, 12, 25)
        moment = timezone.make_aware(datetime.combine(dag, time(12, 15)))
        self._pay(self._order("not_paid", completed_at=moment, order_date=moment))
        nacht = check.dagomzet_vandaag(self._utc(2026, 12, 25, 23, 20))
        volgende_nacht = check.dagomzet_vandaag(self._utc(2026, 12, 26, 23, 20))
        found = {f.key: f for f in check.due_findings(self.tenant, nacht)}
        self.assertEqual(found["paid_without_home"].count(), 0)
        found = {f.key: f for f in check.due_findings(self.tenant, volgende_nacht)}
        self.assertEqual(found["paid_without_home"].count(), 1)

    def test_crontabs_houden_de_dagomzet_op_het_runmoment(self) -> None:
        root = Path(__file__).resolve().parent.parent
        regel = (
            f"{check.DAGOMZET_RUN_UTC.minute} {check.DAGOMZET_RUN_UTC.hour} * * * "
            "/app/scripts/run_cron_command.sh generate_daily_revenue "
        )
        crontabs = [root / "scripts" / "crontab", *sorted((root / "deploy").glob("**/*crontab"))]
        if not INTERNE_CHECKOUT:  # open versie: alleen deploy/zelf/crontab
            crontabs = [c for c in crontabs if c.exists()]
        self.assertGreater(len(crontabs), 1 if INTERNE_CHECKOUT else 0)
        for crontab in crontabs:
            with self.subTest(crontab=crontab.name):
                self.assertIn(regel, crontab.read_text())
