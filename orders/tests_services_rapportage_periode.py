"""Welke omzet de rapportage telt: afhaal-/bezorgdag, t/m vandaag, prognose en nog niet betaald.

Vaste tijd (FrozenTimeMixin): woensdag 6 mei 2026, 12:00.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase, ReportsTimeMixin
from orders.models import Order, OrderLine
from orders.services.rapportage_periode import (
    DATUM_BESTELD,
    DATUM_LEVER,
    dagveld,
    datum_keuze,
    nog_niet_betaald,
    op_dag,
    rapportdag,
    zelfde_punt,
)
from products.models import Product


class _OrderMixin(ReportsTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood PD", vat_category=self.vat_laag
        )

    def _order(
        self,
        *,
        besteld_dagen_terug: int = 0,
        afhalen: date | None = None,
        bedrag: Decimal = Decimal("10.00"),
        betaalwijze: str = "contant",
        soort: str = "pickup",
    ) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=self._fixed_now_minus(besteld_dagen_terug),
            pickup_date=afhalen,
            fulfilment_type=soort,
            payment_method=betaalwijze,
            total=bedrag,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=bedrag,
            total_price=bedrag,
            total_tax=Decimal("0.00"),
        )
        return order


class RapportagePeriodeTests(_OrderMixin):
    def test_datum_keuze_standaard_afhaaldag(self) -> None:
        self.assertEqual(datum_keuze(None), DATUM_LEVER)
        self.assertEqual(datum_keuze("iets"), DATUM_LEVER)
        self.assertEqual(datum_keuze("besteld"), DATUM_BESTELD)
        self.assertEqual(dagveld(DATUM_LEVER), "rapportdag")
        self.assertEqual(dagveld(DATUM_BESTELD), "order__order_date")

    def test_besteld_in_april_voor_mei_telt_in_mei_op_afhaaldag(self) -> None:
        self._order(besteld_dagen_terug=10, afhalen=date(2026, 5, 4))
        regels = OrderLine.objects.filter(order__tenant=self.tenant)
        mei = (date(2026, 5, 1), date(2026, 5, 31))
        april = (date(2026, 4, 1), date(2026, 4, 30))
        self.assertEqual(op_dag(regels, DATUM_LEVER, *mei).count(), 1)
        self.assertEqual(op_dag(regels, DATUM_LEVER, *april).count(), 0)
        self.assertEqual(op_dag(regels, DATUM_BESTELD, *april).count(), 1)

    def test_toonbank_zonder_afhaaldag_telt_op_besteldag(self) -> None:
        self._order(besteld_dagen_terug=1, soort="counter")
        dag = OrderLine.objects.annotate(d=rapportdag()).values_list("d", flat=True).get()
        self.assertEqual(dag, date(2026, 5, 5))

    def test_zelfde_punt_in_vorige_maand(self) -> None:
        self.assertEqual(
            zelfde_punt(date(2026, 5, 1), date(2026, 5, 6), date(2026, 4, 1), date(2026, 4, 30)),
            date(2026, 4, 6),
        )
        # Nooit voorbij het einde van de vorige periode (31 mrt -> feb heeft er 28).
        self.assertEqual(
            zelfde_punt(date(2026, 3, 1), date(2026, 3, 31), date(2026, 2, 1), date(2026, 2, 28)),
            date(2026, 2, 28),
        )

    def test_nog_niet_betaald_telt_alleen_onbetaalde_orders(self) -> None:
        self._order(bedrag=Decimal("10.00"), betaalwijze="contant")
        self._order(bedrag=Decimal("7.50"), betaalwijze="cod")
        self.assertEqual(nog_niet_betaald(self.tenant, OrderLine.objects.all()), Decimal("7.50"))
        self.assertEqual(nog_niet_betaald(self.tenant, OrderLine.objects.none()), Decimal("0"))


class RapportageKpiTellingTests(_OrderMixin):
    def _kpi(self, **extra: str) -> dict[str, Any]:
        resp = self.client.get(
            "/orders/rapportage/api/kpi/",
            {"period": "month", **extra},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data: dict[str, Any] = json.loads(resp.content)
        return data

    def test_al_besteld_voor_later_is_prognose_geen_omzet(self) -> None:
        vandaag = date(2026, 5, 6)
        self._order(afhalen=vandaag, bedrag=Decimal("10.00"))
        self._order(
            afhalen=vandaag + timedelta(days=10), bedrag=Decimal("25.00"), betaalwijze="cod"
        )
        data = self._kpi()
        self.assertEqual(data["revenue_excl"], "10.00")
        self.assertEqual(data["planned_excl"], "25.00")
        self.assertEqual(data["unpaid_excl"], "0.00")
        self.assertEqual(data["until"], "2026-05-06")
        self.assertEqual(data["datum"], "lever")

    def test_op_besteldag_telt_alles_wat_besteld_is(self) -> None:
        self._order(afhalen=date(2026, 5, 16), bedrag=Decimal("25.00"))
        data = self._kpi(datum="besteld")
        self.assertEqual(data["revenue_excl"], "25.00")
        self.assertEqual(data["datum"], "besteld")

    def test_lopende_maand_vergelijkt_tot_hetzelfde_punt(self) -> None:
        self._order(afhalen=date(2026, 5, 5), bedrag=Decimal("20.00"))
        self._order(besteld_dagen_terug=30, afhalen=date(2026, 4, 5), bedrag=Decimal("10.00"))
        self._order(besteld_dagen_terug=10, afhalen=date(2026, 4, 25), bedrag=Decimal("90.00"))
        data = self._kpi()
        self.assertTrue(data["period_running"])
        self.assertEqual(data["previous_to"], "2026-04-06")
        # 20 tegen 10 (t/m 6 april), niet tegen 100 (heel april).
        self.assertEqual(data["trend_percent"], "100.0")

    def test_rapport_datum_form_alleen_twee_keuzes(self) -> None:
        from orders.views.reports_page import RapportDatumForm

        self.assertTrue(RapportDatumForm({"datum": "besteld"}).is_valid())
        self.assertTrue(RapportDatumForm({}).is_valid())
        self.assertFalse(RapportDatumForm({"datum": "gisteren"}).is_valid())
        # Een ongeldige keuze valt terug op de afhaal-/bezorgdag.
        self.assertEqual(self._kpi(datum="gisteren")["datum"], "lever")
