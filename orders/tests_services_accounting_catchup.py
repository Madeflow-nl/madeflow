"""Tests: de inhaalrun boekt precies wat de proefstand toont, en geen tweede keer."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from io import StringIO
from typing import Any

from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin
from orders.models import AccountingConfig, DailyRevenue, Invoice, Order, OrderNoRevenue
from orders.services import accounting_catchup as catchup
from orders.services.daily_revenue import generate_daily_revenue, orders_for_day
from orders.services.order_settlement import reasons_for
from orders.tests_services_revenue_selection import DAG, RevenueSelectionTestCase

VANAF, TOT = DAG - timedelta(days=10), DAG + timedelta(days=10)


class CatchupTestCase(RevenueSelectionTestCase):
    def _plan(self, **kwargs: Any) -> catchup.CatchupPlan:
        return catchup.build_plan(self.tenant, VANAF, TOT, **kwargs)

    def _numbered(self, number: str, payment_method: str = "not_paid", **extra: Any) -> Order:
        return self._order(payment_method, order_number=number, **extra)

    def _invoice(self, **extra: Any) -> Invoice:
        fields: dict[str, Any] = {
            "tenant": self.tenant,
            "invoice_number": f"T-{Invoice.objects.count() + 1}",
            "invoice_date": DAG,
            "due_date": DAG,
            "total_excl_vat": Decimal("7.00"),
            "total_vat": Decimal("0.63"),
            "total_incl_vat": Decimal("7.63"),
            "is_paid": True,
        }
        return Invoice.objects.create(**(fields | extra))


class BuildPlanTests(CatchupTestCase):
    def test_orders_for_day_is_wat_de_dagomzet_boekt(self) -> None:
        order = self._order("not_paid")
        self._pay(order)
        self.assertEqual(list(orders_for_day(self.tenant, DAG)), [order])
        generate_daily_revenue(self.tenant, DAG)
        self.assertEqual(list(orders_for_day(self.tenant, DAG)), [])

    def test_plan_toont_betaald_zonder_thuis_en_wijzigt_niets(self) -> None:
        order = self._order("not_paid")
        self._pay(order)
        plan = self._plan()
        self.assertEqual(plan.days, {DAG: [order]})
        self.assertFalse(plan.is_empty())
        self.assertFalse(DailyRevenue.objects.exists())

    def test_buiten_de_periode_blijft_buiten(self) -> None:
        self._pay(self._order("not_paid"))
        plan = catchup.build_plan(self.tenant, DAG + timedelta(days=1), TOT)
        self.assertTrue(plan.is_empty())

    def test_lijsten_weigeren_wat_niet_past(self) -> None:
        self._numbered("A-1", "mollie")
        self._numbered("A-2")
        plan = self._plan(cash_numbers=["A-1", "A-2", "A-9"], no_revenue_numbers=["A-2"])
        self.assertEqual([o.order_number for o in plan.cash], ["A-2"])
        self.assertEqual(plan.no_revenue, [])
        self.assertEqual(len(plan.refused), 2)

    def test_factuur_alleen_als_de_bestelling_niet_ook_in_een_dagomzet_staat(self) -> None:
        AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird", is_active=True)
        goed = self._invoice()
        dubbel = self._invoice()
        geboekt = self._order("contant")
        generate_daily_revenue(self.tenant, DAG)
        Order.objects.filter(pk=geboekt.pk).update(invoice=dubbel)
        plan = self._plan()
        self.assertEqual(plan.invoices, [goed])
        self.assertEqual(len(plan.refused), 1)


class WaiveOnAccountPlanTests(CatchupTestCase):
    def test_op_rekening_zonder_factuur_mag_in_de_geen_omzet_lijst(self) -> None:
        self._numbered("R-1", "on_account")
        plan = self._plan(cash_numbers=["R-1"])
        self.assertEqual((plan.cash, len(plan.refused)), ([], 1))
        plan = self._plan(no_revenue_numbers=["R-1"])
        self.assertEqual([o.order_number for o in plan.no_revenue], ["R-1"])
        self.assertEqual(plan.refused, [])


class ExecuteTests(CatchupTestCase):
    def test_uitvoeren_boekt_de_lijst_en_een_tweede_run_is_leeg(self) -> None:
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, sync_frequency="weekly"
        )
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        betaald = self._order("not_paid")
        self._pay(betaald)
        contant = self._numbered("C-1")
        gift = self._numbered("G-1")
        factuur = self._invoice()
        reden = reasons_for(self.tenant).get(name="Gift")

        plan = self._plan(cash_numbers=["C-1"], no_revenue_numbers=["G-1"])
        result = catchup.execute(self.tenant, plan, reason=reden, note="Gift aan de buren")

        self.assertEqual(result["contant"], 1)
        self.assertEqual(result["geen_omzet"], 1)
        self.assertEqual(result["facturen"], 1)
        for order in (betaald, contant):
            order.refresh_from_db()
            self.assertIsNotNone(order.daily_revenue_id)
        vastgelegd = OrderNoRevenue.objects.get(order=gift)
        self.assertEqual((vastgelegd.reason_label, vastgelegd.note), ("Gift", "Gift aan de buren"))
        factuur.refresh_from_db()
        self.assertEqual(factuur.accounting_sync_status, "pending")
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="accounting_catchup_executed"
            ).exists()
        )

        opnieuw = self._plan()
        self.assertTrue(opnieuw.is_empty())
        self.assertEqual(DailyRevenue.objects.count(), 1)


class CommandTests(FrozenTimeMixin, CatchupTestCase):
    # Vaste klok: het commando weigert een einddatum van gisteren of later, en die grens
    # hangt anders af van de dag waarop de test draait.
    FIXED_NOW = datetime(2026, 6, 3, 12, 0)

    def _run(self, *args: str) -> str:
        out = StringIO()
        call_command(
            "inhaal_boeking_gaten",
            "--tenant",
            self.tenant.slug,
            "--vanaf",
            VANAF.isoformat(),
            "--tot",
            TOT.isoformat(),
            *args,
            stdout=out,
        )
        return out.getvalue()

    def test_proefstand_toont_de_lijst_en_wijzigt_niets(self) -> None:
        order = self._numbered("P-1")
        self._pay(order)
        uit = self._run()
        self.assertIn("P-1", uit)
        self.assertIn("Proefstand: er is niets gewijzigd.", uit)
        self.assertFalse(DailyRevenue.objects.exists())

    def test_uitvoeren_boekt(self) -> None:
        self._pay(self._numbered("P-2"))
        self.assertIn("Uitgevoerd", self._run("--uitvoeren"))
        self.assertEqual(DailyRevenue.objects.count(), 1)

    def test_uitvoeren_stopt_bij_een_geweigerde_regel(self) -> None:
        with self.assertRaises(CommandError):
            self._run("--contant", "BESTAAT-NIET", "--uitvoeren")

    def test_geen_omzet_vraagt_een_bestaande_reden(self) -> None:
        self._numbered("G-2")
        with self.assertRaises(CommandError):
            self._run("--geen-omzet", "G-2", "--reden", "Bestaat niet")

    def test_gisteren_en_vandaag_blijven_van_de_nachtrun(self) -> None:
        gisteren = timezone.localdate() - timedelta(days=1)
        with self.assertRaises(CommandError):
            call_command(
                "inhaal_boeking_gaten",
                "--tenant",
                self.tenant.slug,
                "--vanaf",
                VANAF.isoformat(),
                "--tot",
                gisteren.isoformat(),
                stdout=StringIO(),
            )

    def test_toelichting_komt_bij_de_bestelling(self) -> None:
        order = self._numbered("G-3")
        self._run(
            "--geen-omzet",
            "G-3",
            "--reden",
            "Oninbaar",
            "--toelichting",
            "La toont het niet",
            "--uitvoeren",
        )
        self.assertEqual(OrderNoRevenue.objects.get(order=order).note, "La toont het niet")
