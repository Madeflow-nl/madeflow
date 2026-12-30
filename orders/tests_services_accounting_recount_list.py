"""Tests: de natelling op de boekingenlijst (lijst naast bestelregels, ADR-0021 regel 6)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, AccountingEntry, DailyRevenue
from orders.services.accounting_entries import capture_entries
from orders.services.accounting_recount import list_per_day_rate, recount_list
from orders.services.daily_revenue import generate_daily_revenue
from orders.services.daily_revenue_correction import handle_order_lines_added_for_daily_revenue
from orders.tests_services_accounting_recount import DAG, LAAG, _booked, _line, _order
from products.models import PriceCategory


class RecountListTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird", list_from=DAG)

    def test_lijstkant_telt_de_geldende_niet_ingetrokken_regels_vanaf_de_ingangsdatum(self) -> None:
        def entry(source: int, sequence: int, incl: str, **extra: Any) -> None:
            AccountingEntry.objects.create(
                tenant=self.tenant,
                kind="daily_revenue",
                source=source,
                sequence=sequence,
                field_version=1,
                revenue_date=extra.pop("day", DAG),
                booking_date=DAG,
                content={"lines": [{"rate": "0.0900", "incl": incl}], "payments": []},
                fingerprint="c" * 64,
                **extra,
            )

        entry(1, 1, "5.00")
        entry(1, 2, "7.00")
        entry(2, 1, "3.00")
        entry(2, 2, "0.00", withdrawn=True)
        entry(3, 1, "9.00", day=DAG - timedelta(days=1))
        self.assertEqual(list_per_day_rate(self.tenant, DAG, DAG), {(DAG, LAAG): Decimal("7.00")})

    def test_dag_met_regel_sluit_en_rij_zonder_regel_is_een_verschil(self) -> None:
        _order(self.customer)
        generate_daily_revenue(self.tenant, DAG)
        missing = recount_list(self.tenant, DAG, DAG)
        self.assertEqual([d.booked for d in missing.differences], [Decimal("0.00")] * 2)
        capture_entries(self.tenant)
        self.assertEqual(recount_list(self.tenant, DAG, DAG).differences, [])

    def test_cent_bij_toegevoegde_regels_exclusief_btw_is_verklaard(self) -> None:
        zakelijk = PriceCategory.objects.create(
            tenant=self.tenant, slug="zakelijk", name="Zakelijk", display_incl_vat=False
        )
        self.customer.price_category = zakelijk
        self.customer.save()
        regel = (Decimal("1.05"), Decimal("0.09"), LAAG)
        order = _order(self.customer, [regel], incl=False, total=Decimal("1.14"))
        _booked(self.tenant)
        order.refresh_from_db()
        added = _line(order, *regel, incl=False)
        correction = handle_order_lines_added_for_daily_revenue(order, [added])
        assert correction is not None
        capture_entries(self.tenant)
        # Lijst 1,14 + 1,14 = 2,28; de telregel over het geheel geeft 2,29.
        self.assertEqual(recount_list(self.tenant, DAG, DAG).differences, [])
        DailyRevenue.objects.filter(pk=correction.pk).update(correction_order=None)
        self.assertEqual(
            [d.delta for d in recount_list(self.tenant, DAG, DAG).differences], [Decimal("-0.01")]
        )
