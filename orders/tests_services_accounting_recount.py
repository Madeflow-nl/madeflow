"""Tests: de natelling legt de geboekte dagomzet naast de bestelregels, en schrijft niets."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from io import StringIO
from typing import Any

from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import DailyRevenue, Invoice, Order, OrderLine
from orders.services import accounting_recount as recount
from orders.services.daily_revenue import generate_daily_revenue
from orders.services.daily_revenue_correction import (
    handle_order_cancellation_for_daily_revenue,
    handle_order_lines_added_for_daily_revenue,
)
from products.models import PriceCategory

DAG = date(2026, 3, 15)
MOMENT = timezone.make_aware(datetime.combine(DAG, datetime.min.time()))
LAAG = Decimal("0.0900")
HOOG = Decimal("0.2100")
# (excl, btw, tarief): 2,00 en 3,00 inclusief, samen 5,00.
TWEE_TARIEVEN = [(Decimal("1.83"), Decimal("0.17"), LAAG), (Decimal("2.48"), Decimal("0.52"), HOOG)]


def _line(order: Order, excl: Decimal, tax: Decimal, rate: Decimal, incl: bool = True) -> OrderLine:
    return OrderLine.objects.create(
        order=order,
        quantity=1,
        unit_price=excl,
        unit_price_incl=excl + tax if incl else None,
        total_price=excl,
        total_tax=tax,
        tax_rate=rate,
    )


def _order(customer: Customer, lines: list[Any] | None = None, **extra: Any) -> Order:
    fields: dict[str, Any] = {
        "tenant": customer.tenant,
        "customer": customer,
        "status": "completed",
        "order_date": MOMENT,
        "completed_at": MOMENT,
        "total": Decimal("5.00"),
        "payment_method": "mollie",
    }
    incl = extra.pop("incl", True)
    order = Order.objects.create(**(fields | extra))
    for excl, tax, rate in TWEE_TARIEVEN if lines is None else lines:
        _line(order, excl, tax, rate, incl)
    return order


def _booked(tenant: Any) -> DailyRevenue:
    """Genereer de dag en zet hem op geboekt, zodat een wijziging een correctie geeft."""
    generate_daily_revenue(tenant, DAG)
    row = DailyRevenue.objects.get(tenant=tenant, date=DAG, is_correction=False)
    row.mark_synced("ext-1")
    return row


class RecountClosesTests(MadeFlowTestCase):
    def assertSluit(self, days: int = 1) -> None:  # noqa: N802
        result = recount.recount(self.tenant)
        self.assertEqual(result.differences, [])
        self.assertEqual(result.days, days)

    def test_dag_met_twee_tarieven_sluit(self) -> None:
        _order(self.customer)
        _order(self.customer)
        generate_daily_revenue(self.tenant, DAG)
        self.assertSluit()
        self.assertEqual(
            recount.orders_per_day_rate(self.tenant),
            {(DAG, LAAG): Decimal("4.00"), (DAG, HOOG): Decimal("6.00")},
        )

    def test_annulering_na_het_boeken_sluit(self) -> None:
        blijft, weg = _order(self.customer), _order(self.customer)
        _booked(self.tenant)
        weg.refresh_from_db()
        handle_order_cancellation_for_daily_revenue(weg)
        self.assertSluit()
        self.assertEqual(recount.booked_per_day_rate(self.tenant)[(DAG, LAAG)], Decimal("2.00"))
        self.assertTrue(Order.objects.filter(pk=blijft.pk, daily_revenue__isnull=False).exists())

    def test_nakomer_met_plus_correctie_sluit(self) -> None:
        _order(self.customer)
        _booked(self.tenant)
        _order(self.customer)
        generate_daily_revenue(self.tenant, DAG)
        self.assertEqual(DailyRevenue.objects.filter(is_correction=True).count(), 1)
        self.assertSluit()

    def test_toegevoegde_regels_sluiten(self) -> None:
        order = _order(self.customer)
        _booked(self.tenant)
        order.refresh_from_db()
        added = _line(order, Decimal("2.75"), Decimal("0.25"), LAAG)
        self.assertIsNotNone(handle_order_lines_added_for_daily_revenue(order, [added]))
        self.assertSluit()

    def test_betaalde_gesplitste_bestelling_telt_een_keer(self) -> None:
        _order(self.customer, is_split_parent=True)
        _order(self.customer, paid_via_split_parent=True)
        generate_daily_revenue(self.tenant, DAG)
        self.assertSluit()
        self.assertEqual(sum(recount.orders_per_day_rate(self.tenant).values()), Decimal("5.00"))

    def test_prijzen_exclusief_btw_sluiten_volgens_de_telregel(self) -> None:
        """Exclusief: btw over de som per tarief (0,19), niet de som van de regel-btw (0,18)."""
        zakelijk = PriceCategory.objects.create(
            tenant=self.tenant, slug="zakelijk", name="Zakelijk", display_incl_vat=False
        )
        self.customer.price_category = zakelijk
        self.customer.save()
        regels = [(Decimal("1.05"), Decimal("0.09"), LAAG)] * 2
        _order(self.customer, regels, incl=False, total=Decimal("2.29"))
        generate_daily_revenue(self.tenant, DAG)
        self.assertSluit()
        self.assertEqual(recount.orders_per_day_rate(self.tenant), {(DAG, LAAG): Decimal("2.29")})

    def test_tarief_met_en_zonder_nullen_is_dezelfde_sleutel(self) -> None:
        row = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=DAG,
            vat_breakdown=[{"rate": "0.09", "base": "1.83", "amount": "0.17"}],
        )
        _order(self.customer, [TWEE_TARIEVEN[0]], daily_revenue=row)
        self.assertSluit()


class RecountFindsTests(MadeFlowTestCase):
    def test_gewijzigde_regel_na_het_boeken_is_een_verschil(self) -> None:
        order = _order(self.customer)
        _booked(self.tenant)
        OrderLine.objects.filter(order=order, tax_rate=LAAG).update(total_price=Decimal("2.83"))
        result = recount.recount(self.tenant)
        self.assertEqual(
            result.differences,
            [recount.Difference(DAG, LAAG, Decimal("2.00"), Decimal("3.00"))],
        )
        self.assertEqual(result.differences[0].delta, Decimal("-1.00"))

    def test_rij_van_de_oude_rekenwijze_telt_alleen_op_verzoek(self) -> None:
        DailyRevenue.objects.create(
            tenant=self.tenant,
            date=DAG,
            incl_grondslag_betaald=False,
            vat_breakdown=[{"rate": "0.09", "base": "9.00", "amount": "0.81"}],
        )
        self.assertEqual(recount.recount(self.tenant).days, 0)
        self.assertEqual(len(recount.recount(self.tenant, include_legacy=True).differences), 1)

    def test_periode_begrenst_de_telling(self) -> None:
        _order(self.customer)
        generate_daily_revenue(self.tenant, DAG)
        self.assertEqual(recount.recount(self.tenant, since=date(2026, 3, 16)).days, 0)
        self.assertEqual(recount.recount(self.tenant, until=date(2026, 3, 14)).days, 0)

    def test_hangt_waar_hij_niet_hoort(self) -> None:
        """Geannuleerd, terugbetaald of met factuur en toch aan een dagomzet: te hoge omzet."""
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="T-1",
            invoice_date=DAG,
            due_date=DAG,
            total_excl_vat=Decimal("4.31"),
            total_vat=Decimal("0.69"),
            total_incl_vat=Decimal("5.00"),
        )
        goed = _order(self.customer)
        fout = {
            _order(self.customer, status="cancelled").pk,
            _order(self.customer, refunded_at=MOMENT).pk,
            _order(self.customer, invoice=invoice).pk,
        }
        row = DailyRevenue.objects.create(tenant=self.tenant, date=DAG)
        Order.objects.filter(pk__in=fout | {goed.pk}).update(daily_revenue=row)
        direct = recount.misplaced_orders(self.tenant)
        self.assertEqual(set(direct.values_list("pk", flat=True)), fout)
        self.assertEqual(recount.recount(self.tenant).misplaced.count(), 3)


class RecountTenantTests(TwoTenantTestCase):
    def test_andere_bakkerij_telt_niet_mee(self) -> None:
        DailyRevenue.objects.create(
            tenant=self.other_tenant,
            date=DAG,
            vat_breakdown=[{"rate": "0.09", "base": "9.00", "amount": "0.81"}],
        )
        self.assertEqual(recount.recount(self.tenant).differences, [])
        self.assertEqual(len(recount.recount(self.other_tenant).differences), 1)


class RecountCommandTests(MadeFlowTestCase):
    def _run(self, *args: str) -> str:
        out = StringIO()
        call_command("natelling_dagomzet", "--tenant", self.tenant.slug, *args, stdout=out)
        return out.getvalue()

    def test_commando_schrijft_niets_en_toont_het_verschil(self) -> None:
        order = _order(self.customer)
        _booked(self.tenant)
        OrderLine.objects.filter(order=order, tax_rate=LAAG).update(total_price=Decimal("2.83"))
        with CaptureQueriesContext(connection) as queries:
            output = self._run("--vanaf", "2026-03-01", "--tot", "2026-03-31")
        self.assertIn("2026-03-15 9%: geboekt 2.00, bestelregels 3.00, verschil -1.00", output)
        self.assertIn("1 dagen, 1 verschillen, 0 hangt waar hij niet hoort", output)
        self.assertTrue(queries.captured_queries)
        for query in queries.captured_queries:
            # Postgres leest de regels via een cursor: DECLARE ... CURSOR FOR SELECT.
            sql = query["sql"].lstrip().upper()
            reads = sql.startswith("SELECT") or (
                sql.startswith("DECLARE") and " CURSOR FOR SELECT " in sql
            )
            self.assertTrue(reads or sql.startswith(("FETCH", "CLOSE")), query["sql"][:120])

    def test_commando_zonder_verschil_meldt_nul(self) -> None:
        _order(self.customer)
        generate_daily_revenue(self.tenant, DAG)
        self.assertIn("1 dagen, 0 verschillen, 0 hangt waar hij niet hoort", self._run())
