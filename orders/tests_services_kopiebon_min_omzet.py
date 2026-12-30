"""Een creditdocument op een kopiebon wordt een min-regel in de dagomzet."""

from __future__ import annotations

from decimal import Decimal

from django.db.models import Sum

from orders.models import DailyRevenue, Order
from orders.services.daily_revenue import generate_daily_revenue
from orders.services.invoice_service import create_invoice_for_order
from orders.tests_services_kopiebon import KopiebonBase


class MinOmzetTests(KopiebonBase):
    """Een creditdocument op een kopiebon wordt een min-regel in de dagomzet."""

    def _credit(self, order: Order, nieuw_aantal: int = 0):  # type: ignore[no-untyped-def]
        from orders.services.credit_note_service import create_credit_note
        from orders.services.credit_refund_service import book_credit_note

        invoice = create_invoice_for_order(order, tenant=self.tenant)
        credit = create_credit_note(invoice, [{"line_index": 0, "new_quantity": nieuw_aantal}])
        book_credit_note(credit)
        credit.refresh_from_db()
        return credit

    def test_credit_wordt_min_regel_op_de_betaalwijze(self) -> None:
        order = self._order(betaalwijze="mollie")
        generate_daily_revenue(self.tenant, self.dag)

        credit = self._credit(order)

        regel = credit.min_omzet
        assert regel is not None
        self.assertTrue(regel.is_correction)
        self.assertEqual(regel.total_incl_vat, Decimal("-7.63"))
        self.assertEqual(
            sum(Decimal(r["amount"]) for r in regel.payment_breakdown), Decimal("-7.63")
        )
        totaal = DailyRevenue.objects.aggregate(s=Sum("total_incl_vat"))["s"]
        self.assertEqual(totaal, Decimal("0.00"))
        self.assertEqual(credit.accounting_sync_status, "via_dagomzet")

    def test_min_regel_volgt_de_vorm_van_de_dagomzet(self) -> None:
        order = self._order(betaalwijze="mollie")
        generate_daily_revenue(self.tenant, self.dag)
        order.refresh_from_db()
        dag = order.daily_revenue
        assert dag is not None

        regel = self._credit(order).min_omzet
        assert regel is not None

        self.assertEqual(
            [r["rate"] for r in regel.vat_breakdown], [r["rate"] for r in dag.vat_breakdown]
        )
        self.assertEqual(
            [(r["ledger_category"], r["category_name"]) for r in regel.category_breakdown],
            [(r["ledger_category"], r["category_name"]) for r in dag.category_breakdown],
        )
        self.assertEqual(
            [r["method"] for r in regel.payment_breakdown],
            [r["method"] for r in dag.payment_breakdown],
        )

    def test_twee_keer_boeken_maakt_een_regel(self) -> None:
        from orders.services.kopiebon_min_omzet import boek_min_omzet

        order = self._order()
        generate_daily_revenue(self.tenant, self.dag)
        credit = self._credit(order)

        self.assertEqual(boek_min_omzet(credit), credit.min_omzet)
        self.assertEqual(DailyRevenue.objects.filter(is_correction=True).count(), 1)
