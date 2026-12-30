"""Dagomzet in de incl-stand sluit op het betaalde bedrag (PLAN_DAGOMZET_CENT, stap 1).

Aanleiding KRS-2026-2605 / factuur KRS-2026-0149: vier regels incl. 9% btw,
14,00 + 19,50 + 11,00 + 8,00 = 52,50 betaald. Per regel afgerond excl:
12,84 + 17,89 + 10,09 + 7,34 = 48,16. Btw per tarief uit het incl-totaal:
52,50 x 9/109 = 4,33. Grondslag hoort dus 52,50 - 4,33 = 48,17 te zijn; de
dagomzet en de correctie telden 48,16 en kwamen een cent naast het geld uit.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import DailyRevenue, Order, OrderLine, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue, lines_excl_total
from orders.services.daily_revenue_correction import (
    handle_order_cancellation_for_daily_revenue,
    handle_order_lines_added_for_daily_revenue,
)
from orders.services.integrity import _check_dr_total_mismatch
from products.models import Product

# (incl, excl per regel afgerond, btw per regel) bij 9%.
_ZZA_LINES = [
    (Decimal("14.00"), Decimal("12.84"), Decimal("1.16")),
    (Decimal("19.50"), Decimal("17.89"), Decimal("1.61")),
    (Decimal("11.00"), Decimal("10.09"), Decimal("0.91")),
    (Decimal("8.00"), Decimal("7.34"), Decimal("0.66")),
]


def _sum(rows: list[dict[str, str]], key: str) -> Decimal:
    return sum((Decimal(row[key]) for row in rows), Decimal("0"))


class DagomzetInclStandSluitOpBetaaldBedragTests(MadeFlowTestCase):
    """Het ZZA-voorbeeld: dagomzet en correctie tellen op tot 52,50."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.target_date = date(2026, 11, 12)

    def _zza_order(self) -> Order:
        order_dt = timezone.make_aware(datetime.combine(self.target_date, datetime.min.time()))
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=order_dt,
            completed_at=order_dt,
            pickup_date=self.target_date,
            pickup_location=self.location,
            total=Decimal("52.50"),
            total_tax=Decimal("4.33"),
            payment_method="mollie",
        )
        for incl, excl, tax in _ZZA_LINES:
            OrderLine.objects.create(
                order=order,
                product=self.product,
                quantity=1,
                unit_price=excl,
                unit_price_incl=incl,  # incl-stand (B2C)
                total_price=excl,
                total_tax=tax,
                tax_rate=Decimal("0.0900"),
            )
        return order

    def _assert_sluit(self, dr: DailyRevenue, sign: Decimal) -> None:
        totals = (dr.total_excl_vat, dr.total_vat, dr.total_incl_vat)
        assert totals == (
            sign * Decimal("48.17"),
            sign * Decimal("4.33"),
            sign * Decimal("52.50"),
        ), totals
        # Journaal: geld = categorie-excl + btw, en dat is het betaalde bedrag.
        assert _sum(dr.payment_breakdown, "amount") == sign * Decimal("52.50")
        assert _sum(dr.category_breakdown, "excl_vat") == sign * Decimal("48.17")
        # SnelStart boekt per categorie excl + tax met tax als btwBedrag: moet 4,33 zijn.
        assert _sum(dr.category_breakdown, "tax") == sign * Decimal("4.33")
        assert _sum(dr.vat_breakdown, "base") == sign * Decimal("48.17")
        assert _sum(dr.vat_breakdown, "amount") == sign * Decimal("4.33")
        assert _sum(dr.ledger_vat_breakdown, "base") == sign * Decimal("48.17")
        assert _sum(dr.ledger_vat_breakdown, "amount") == sign * Decimal("4.33")

    def test_dagomzet_sluit_op_52_50(self) -> None:
        self._zza_order()
        generate_daily_revenue(self.tenant, self.target_date)

        dr = DailyRevenue.objects.get(
            tenant=self.tenant, date=self.target_date, is_correction=False
        )
        self._assert_sluit(dr, Decimal("1"))

    def test_correctie_boekt_min_52_50(self) -> None:
        order = self._zza_order()
        generate_daily_revenue(self.tenant, self.target_date)
        DailyRevenue.objects.filter(tenant=self.tenant, is_correction=False).update(
            accounting_sync_status="synced"
        )
        order.refresh_from_db()

        correction = handle_order_cancellation_for_daily_revenue(order)

        assert correction is not None
        self._assert_sluit(correction, Decimal("-1"))

    def test_categorie_excl_plus_btw_is_betaald_en_regelsom_apart(self) -> None:
        """De cent landt op de categorie, de btw gaat er even ver tegenin; regelsom blijft 48,16."""
        self._zza_order()
        generate_daily_revenue(self.tenant, self.target_date)

        dr = DailyRevenue.objects.get(
            tenant=self.tenant, date=self.target_date, is_correction=False
        )
        [cat] = dr.category_breakdown
        assert Decimal(cat["excl_vat"]) + Decimal(cat["tax"]) == Decimal("52.50")
        assert dr.lines_excl_vat == Decimal("48.16")
        assert lines_excl_total(OrderLine.objects.filter(order__daily_revenue=dr)) == Decimal(
            "48.16"
        )

    def _upsell_8_euro(self, order: Order) -> OrderLine:
        line = OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("7.34"),
            unit_price_incl=Decimal("8.00"),
            total_price=Decimal("7.34"),
            total_tax=Decimal("0.66"),
            tax_rate=Decimal("0.0900"),
        )
        order.total = Decimal("60.50")
        order.save(update_fields=["total"])
        return line

    def test_upsell_op_gesyncte_incl_dagomzet_boekt_en_niet_dubbel(self) -> None:
        """Afronding telt niet op (48,17 + 7,34 is geen 55,50); de guard leunt op de regelsom."""
        order = self._zza_order()
        generate_daily_revenue(self.tenant, self.target_date)
        DailyRevenue.objects.get(tenant=self.tenant, is_correction=False).mark_synced("ext-1")
        order.refresh_from_db()
        added = self._upsell_8_euro(order)

        correction = handle_order_lines_added_for_daily_revenue(order, [added])

        assert correction is not None
        assert correction.total_incl_vat == Decimal("8.00")
        assert correction.lines_excl_vat == Decimal("7.34")
        assert _sum(correction.payment_breakdown, "amount") == Decimal("8.00")
        # Tweede aanroep met dezelfde toevoeging: al geboekt, geen tweede correctie.
        assert handle_order_lines_added_for_daily_revenue(order, [added]) is None
        assert DailyRevenue.objects.filter(tenant=self.tenant, is_correction=True).count() == 1
        # Geld over dagomzet en correctie samen = alles wat de klant betaalde.
        total = sum(
            (dr.total_incl_vat for dr in DailyRevenue.objects.filter(tenant=self.tenant)),
            Decimal("0"),
        )
        assert total == Decimal("60.50")

    def test_integriteitscheck_ziet_geen_vals_verschil(self) -> None:
        """Twintig regels van 0,05 incl: regelsom 1,00, grondslag 0,92 (8 cent, ruim buiten de marge)."""
        order = self._zza_order()
        OrderLine.objects.filter(order=order).delete()
        for _ in range(20):
            OrderLine.objects.create(
                order=order,
                product=self.product,
                quantity=1,
                unit_price=Decimal("0.05"),
                unit_price_incl=Decimal("0.05"),
                total_price=Decimal("0.05"),
                total_tax=Decimal("0.00"),
                tax_rate=Decimal("0.0900"),
            )
        generate_daily_revenue(self.tenant, self.target_date)

        dr = DailyRevenue.objects.get(tenant=self.tenant, is_correction=False)
        assert (dr.total_excl_vat, dr.total_vat, dr.total_incl_vat) == (
            Decimal("0.92"),
            Decimal("0.08"),
            Decimal("1.00"),
        )
        assert _check_dr_total_mismatch(self.tenant)["status"] == "ok"

    def test_terugboeking_van_oude_boeking_spiegelt_die_boeking(self) -> None:
        """Dagomzet van vóór de fix (48,16 / 52,49): annulering na deploy draait precies dat terug."""
        order = self._zza_order()
        generate_daily_revenue(self.tenant, self.target_date)
        # Zoals migratie 0094 een bestaande boeking achterlaat: oude rekenwijze.
        DailyRevenue.objects.filter(tenant=self.tenant, is_correction=False).update(
            total_excl_vat=Decimal("48.16"),
            total_incl_vat=Decimal("52.49"),
            lines_excl_vat=Decimal("48.16"),
            incl_grondslag_betaald=False,
            accounting_sync_status="synced",
        )
        order.refresh_from_db()

        correction = handle_order_cancellation_for_daily_revenue(order)

        assert correction is not None
        assert (correction.total_excl_vat, correction.total_vat, correction.total_incl_vat) == (
            Decimal("-48.16"),
            Decimal("-4.33"),
            Decimal("-52.49"),
        )
        assert _sum(correction.payment_breakdown, "amount") == Decimal("-52.49")
        netto = sum(
            (dr.total_excl_vat for dr in DailyRevenue.objects.filter(tenant=self.tenant)),
            Decimal("0"),
        )
        assert netto == Decimal("0.00")
