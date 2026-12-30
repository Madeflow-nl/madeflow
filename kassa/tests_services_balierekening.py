"""Gesplitste toonbankverkoop: tijdelijke balierekening, afronden en teruggeven."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from kassa.models import Table
from kassa.services.balierekening import geef_terug, list_balie, open_balierekening
from kassa.services.kastelling import systeem_kasgeld
from kassa.services.tafelplan import (
    TableError,
    list_tables,
    open_tables_overview,
    save_floor_plan,
    split_pay_table,
)
from kassa.tests_services_tafelplan import _TafelFixtureMixin
from orders.models import DailyRevenue, Order
from orders.services.daily_revenue import generate_daily_revenue
from payments.models import Payment, Refund


class BalierekeningTests(_TafelFixtureMixin, TwoTenantTestCase):
    def _open(self, sleutel: object = None) -> Table:
        return open_balierekening(
            tenant=self.tenant,
            actor=self.user,
            lines=self._lines(qty=4),
            idempotency_key=sleutel or uuid4(),  # type: ignore[arg-type]
        )

    def _betaal(self, tafel: Table, methode: str, bedrag: Decimal) -> dict[str, object]:
        return split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=tafel.pk,
            method=methode,
            amount=bedrag,
        )

    def test_balierekening_staat_bij_open_tafels_maar_niet_op_het_plan(self) -> None:
        tafel = self._open()

        self.assertTrue(tafel.naam.startswith("Balie "))
        self.assertEqual(list_tables(tenant=self.tenant), [])
        self.assertEqual([t.pk for t in list_balie(tenant=self.tenant)], [tafel.pk])
        self.assertEqual(len(open_tables_overview(tenant=self.tenant)), 1)
        self.assertEqual(list_balie(tenant=self.other_tenant), [])

    def test_zaal_opslaan_laat_de_balierekening_staan(self) -> None:
        tafel = self._open()

        save_floor_plan(tenant=self.tenant, actor=self.user, tafels=self._plan("Tafel 1"))

        self.assertTrue(Table.objects.for_tenant(self.tenant).filter(pk=tafel.pk).exists())

    def test_dubbele_tik_geeft_dezelfde_rekening(self) -> None:
        sleutel = uuid4()

        self.assertEqual(self._open(sleutel).pk, self._open(sleutel).pk)
        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), 1)

    def test_twee_rekeningen_in_dezelfde_minuut_botsen_niet(self) -> None:
        self.assertNotEqual(self._open().naam, self._open().naam)

    def test_gemengd_voldaan_rondt_af_en_de_dagomzet_klopt(self) -> None:
        tafel = self._open()
        order = tafel.current_order
        assert order is not None
        self._betaal(tafel, "contant", Decimal("5.00"))

        uit = self._betaal(tafel, "pin", order.total - Decimal("5.00"))

        order.refresh_from_db()
        self.assertTrue(uit["klaar"])
        self.assertEqual(order.status, "completed")
        self.assertEqual(list_balie(tenant=self.tenant), [])
        [dag] = generate_daily_revenue(self.tenant, timezone.localdate())
        self.assertEqual(
            {r["method"]: Decimal(r["amount"]) for r in dag.payment_breakdown},
            {"contant": Decimal("5.00"), "pin": order.total - Decimal("5.00")},
        )

    def test_vrije_rekening_wordt_bij_de_volgende_opgeruimd(self) -> None:
        eerste = self._open()
        assert eerste.current_order is not None
        self._betaal(eerste, "contant", eerste.current_order.total)

        self._open()

        self.assertFalse(Table.objects.for_tenant(self.tenant).filter(pk=eerste.pk).exists())

    def test_teruggeven_haalt_het_geld_uit_de_kassalade_en_laat_de_verkoop_vervallen(self) -> None:
        tafel = self._open()
        order = tafel.current_order
        assert order is not None
        self._betaal(tafel, "contant", Decimal("5.00"))
        self._betaal(tafel, "pin", Decimal("2.00"))

        geef_terug(tenant=self.tenant, actor=self.user, table_id=tafel.pk, bedrag=Decimal("7.00"))

        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        self.assertFalse(order.at_open_table)
        self.assertEqual(Refund.objects.filter(payment__order=order).count(), 2)
        self.assertEqual(list_balie(tenant=self.tenant), [])
        # 5 contant erin, 7 contant eruit: het pindeel komt ook uit de lade.
        nu = timezone.now() + timedelta(minutes=1)
        self.assertEqual(systeem_kasgeld(self.tenant, None, nu), Decimal("-2.00"))
        self.assertEqual(generate_daily_revenue(self.tenant, timezone.localdate()), [])
        # In de boekhouding: het pindeel blijft bij pin, het contante geld gaat de kas uit.
        [rij] = DailyRevenue.objects.filter(tenant=self.tenant)
        self.assertEqual(
            {p["method"]: Decimal(p["amount"]) for p in rij.payment_breakdown},
            {"pin": Decimal("2.00"), "contant": Decimal("-2.00")},
        )

    def test_teruggeven_weigert_bij_ander_bedrag_geld_onderweg_en_andere_zaak(self) -> None:
        tafel = self._open()
        self._betaal(tafel, "contant", Decimal("5.00"))

        for tenant, bedrag in ((self.tenant, "4.00"), (self.other_tenant, "5.00")):
            with self.assertRaises(TableError):
                geef_terug(
                    tenant=tenant, actor=self.user, table_id=tafel.pk, bedrag=Decimal(bedrag)
                )
        Payment.objects.create(
            order=tafel.current_order,
            amount=Decimal("1.00"),
            status="pending",
            mollie_payment_id="tr_loopt",
        )
        with self.assertRaises(TableError):
            geef_terug(
                tenant=self.tenant, actor=self.user, table_id=tafel.pk, bedrag=Decimal("5.00")
            )
        self.assertFalse(Refund.objects.exists())

    def test_een_gewone_tafel_kan_niet_via_teruggeven_vervallen(self) -> None:
        [tafel] = save_floor_plan(tenant=self.tenant, actor=self.user, tafels=self._plan("T1"))

        with self.assertRaises(TableError):
            geef_terug(tenant=self.tenant, actor=self.user, table_id=tafel.pk, bedrag=Decimal("0"))
