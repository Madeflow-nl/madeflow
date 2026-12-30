"""Retour per post als inleg in de voorraad (COMMIT_27a)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from orders.models import Order, OrderLine, Retour, RetourRegel, RetourStatus
from production.models import StockCorrection
from production.services.stock_estimate import (
    bereken_voorraad_saldo,
    boek_voorraad_correctie,
    bulk_nu_stand,
    bulk_voorraad_delen,
    geschatte_stand_op,
)
from production.services.stock_retour import retour_inleg_rijen, retour_venster_filter
from production.tests.test_services_voorraad_correctie import TELDAG, VoorraadCorrectieBase

DAG_NA = TELDAG + timedelta(days=1)


def _moment(dag: date, uur: int) -> datetime:
    return timezone.make_aware(datetime(dag.year, dag.month, dag.day, uur, 0))


class StockRetourTests(VoorraadCorrectieBase):
    def setUp(self) -> None:
        super().setUp()
        self._stock(10)
        self.verkoop = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            total=Decimal("6"),
            production_date=TELDAG,
            fulfilment_type="delivery",
            shipping_method="pakket",
        )
        self.regel = OrderLine.objects.create(
            order=self.verkoop,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2"),
            total_price=Decimal("6"),
        )

    def _retour(
        self, ontvangen_op: datetime, *, terug: bool = True, status: str = RetourStatus.ONTVANGEN
    ) -> Retour:
        retour = Retour.objects.create(tenant=self.tenant, order=self.verkoop, status=status)
        Retour.objects.filter(pk=retour.pk).update(ontvangen_op=ontvangen_op)
        RetourRegel.objects.create(
            retour=retour,
            orderregel=self.regel,
            aantal=1,
            ontvangen_aantal=1,
            terug_in_verkoop=terug,
        )
        return retour

    def test_terug_in_de_verkoop_telt_een_keer(self) -> None:
        self.assertEqual(geschatte_stand_op(self.tenant, self.product, DAG_NA), 7)
        self._retour(_moment(DAG_NA, 10))
        self.assertEqual(geschatte_stand_op(self.tenant, self.product, DAG_NA), 8)
        self.assertEqual(bulk_nu_stand(self.tenant, DAG_NA)[self.product.pk], 8)
        self.assertEqual(bereken_voorraad_saldo(self.tenant, TELDAG, DAG_NA)[self.product.pk], 8)

    def test_zonder_vinkje_of_niet_ontvangen_geen_effect(self) -> None:
        self._retour(_moment(DAG_NA, 10), terug=False)
        self._retour(_moment(DAG_NA, 10), status=RetourStatus.LABEL_VERSTUURD)
        self.assertEqual(geschatte_stand_op(self.tenant, self.product, DAG_NA), 7)

    def test_terugbetaald_blijft_tellen(self) -> None:
        self._retour(_moment(DAG_NA, 10), status=RetourStatus.TERUGBETAALD)
        self.assertEqual(geschatte_stand_op(self.tenant, self.product, DAG_NA), 8)

    def test_teldag_voor_en_na_de_telling(self) -> None:
        boek_voorraad_correctie(
            tenant=self.tenant,
            product=self.product,
            correction_date=DAG_NA,
            gecorrigeerde_stand=5,
            actor=self.user,
        )
        geteld = _moment(DAG_NA, 12)
        StockCorrection.objects.for_tenant(self.tenant).update(created_at=geteld)
        self._retour(geteld - timedelta(hours=1))  # zit al in het getelde getal
        self.assertEqual(geschatte_stand_op(self.tenant, self.product, DAG_NA), 5)
        self._retour(geteld + timedelta(hours=1))
        self.assertEqual(geschatte_stand_op(self.tenant, self.product, DAG_NA), 6)

    def test_product_zonder_voorraad_geen_effect(self) -> None:
        los = self._voorraad_product("Los", houd_voorraad=False)
        self.regel.product = los
        self.regel.save()
        self._retour(_moment(DAG_NA, 10))
        self.assertNotIn(los.pk, bulk_nu_stand(self.tenant, DAG_NA))

    def test_andere_tenant_telt_niet(self) -> None:
        self._retour(_moment(DAG_NA, 10))
        rijen = list(
            retour_inleg_rijen(
                self.other_tenant, retour_venster_filter([self.product.pk], TELDAG, DAG_NA)
            )
        )
        self.assertEqual(rijen, [])

    def test_query_budget_blijft_drie(self) -> None:
        self._retour(_moment(DAG_NA, 10))
        extra = [self._voorraad_product(f"Extra {i}") for i in range(5)]
        families = {p.pk: [p.pk] for p in [self.product, *extra]}
        with CaptureQueriesContext(connection) as ctx:
            delen = bulk_voorraad_delen(self.tenant, families, DAG_NA)
        self.assertEqual(len(ctx.captured_queries), 3)
        self.assertEqual(delen[self.product.pk].beschikbaar_gemaakt, 11)
