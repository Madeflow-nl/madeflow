"""Tests voor het samenvoegen van twee lopende tafels.

Twee gezelschappen schuiven aan bij elkaar: de ene rekening gaat bij de andere,
tegen de prijzen die er al op stonden. De weigeringen zijn hier belangrijker dan
de happy path, want samenvoegen is niet terug te draaien.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa.services.tafel_samenvoegen import merge_tables
from kassa.services.tafelplan import (
    TableError,
    open_table,
    save_floor_plan,
    settle_table,
    split_pay_table,
)
from kassa.tests_services_tafelplan import _TafelFixtureMixin
from orders.models import Order
from payments.models import Payment


class _TweeTafelsMixin(_TafelFixtureMixin):
    """Twee getekende tafels, klaar om er gezelschappen op te zetten."""

    def setUp(self) -> None:
        super().setUp()
        self.van, self.naar = save_floor_plan(
            tenant=self.tenant,  # type: ignore[attr-defined]
            actor=self.user,  # type: ignore[attr-defined]
            tafels=self._plan("Tafel 1", "Tafel 2"),
        )

    def _open(self, tafel_pk: int, qty: int = 2) -> Order:
        return open_table(
            tenant=self.tenant,  # type: ignore[attr-defined]
            actor=self.user,  # type: ignore[attr-defined]
            table_id=tafel_pk,
            lines=self._lines(qty=qty),
        )


class TafelSamenvoegenTests(_TweeTafelsMixin, MadeFlowTestCase):
    def test_de_rekening_schuift_compleet_naar_de_andere_tafel(self) -> None:
        order_van = self._open(self.van.pk, qty=2)
        order_naar = self._open(self.naar.pk, qty=3)
        som = order_van.total + order_naar.total

        blijft = merge_tables(
            tenant=self.tenant, actor=self.user, van_id=self.van.pk, naar_id=self.naar.pk
        )

        self.van.refresh_from_db()
        self.naar.refresh_from_db()
        order_van.refresh_from_db()
        order_naar.refresh_from_db()

        self.assertEqual(blijft.pk, self.naar.pk)
        self.assertFalse(self.van.is_bezet)
        self.assertIsNone(self.van.last_order_at)
        self.assertTrue(self.naar.is_bezet)
        self.assertEqual(self.naar.current_order_id, order_naar.pk)
        self.assertEqual(order_naar.lines.count(), 2)
        self.assertEqual(order_naar.total, som)
        self.assertEqual(order_naar.outstanding_balance, som)
        self.assertEqual(order_van.lines.count(), 0)
        self.assertEqual(order_van.status, "cancelled")
        self.assertFalse(order_van.at_open_table)

    def test_de_prijs_van_de_bronregel_gaat_ongewijzigd_mee(self) -> None:
        """Niet herprijzen: de gast heeft besteld tegen de prijs die er stond."""
        order_van = self._open(self.van.pk, qty=2)
        self._open(self.naar.pk, qty=1)
        regel = order_van.lines.get()
        prijs_voor = regel.unit_price_incl_vat

        merge_tables(tenant=self.tenant, actor=self.user, van_id=self.van.pk, naar_id=self.naar.pk)

        regel.refresh_from_db()
        self.naar.refresh_from_db()
        self.assertEqual(regel.unit_price_incl_vat, prijs_voor)
        self.assertEqual(regel.order_id, self.naar.current_order_id)

    def test_samenvoegen_schrijft_een_auditregel(self) -> None:
        self._open(self.van.pk)
        self._open(self.naar.pk)

        merge_tables(tenant=self.tenant, actor=self.user, van_id=self.van.pk, naar_id=self.naar.pk)

        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="tafel_samengevoegd", target_id=self.naar.pk
            ).exists()
        )

    def test_samenvoegen_mailt_de_gast_niet_over_een_annulering(self) -> None:
        order_van = self._open(self.van.pk)
        self._open(self.naar.pk)
        # Een tafel-order heeft normaal geen klant; met klant zou de
        # annuleermail wel afgaan als de service hem niet onderdrukte.
        Order.objects.filter(pk=order_van.pk).update(customer=self.customer)

        with patch("orders.services._order_status_email.enqueue") as mail:
            merge_tables(
                tenant=self.tenant, actor=self.user, van_id=self.van.pk, naar_id=self.naar.pk
            )

        mail.assert_not_called()

    def test_samenvoegen_maakt_geen_dagomzet_correctie(self) -> None:
        """Een lopende tafel is not_paid en staat dus in geen enkele dagomzet."""
        order_van = self._open(self.van.pk)
        self._open(self.naar.pk)

        with patch(
            "orders.services.daily_revenue_correction.handle_order_cancellation_for_daily_revenue"
        ) as correctie:
            merge_tables(
                tenant=self.tenant, actor=self.user, van_id=self.van.pk, naar_id=self.naar.pk
            )

        correctie.assert_not_called()
        order_van.refresh_from_db()
        self.assertIsNone(order_van.daily_revenue)


class TafelSamenvoegenWeigeringTests(_TweeTafelsMixin, MadeFlowTestCase):
    """Elke reden om niet samen te voegen laat beide rekeningen ongemoeid."""

    def test_dezelfde_tafel_weigert(self) -> None:
        self._open(self.van.pk)

        with self.assertRaises(TableError):
            merge_tables(
                tenant=self.tenant, actor=self.user, van_id=self.van.pk, naar_id=self.van.pk
            )

    def test_een_vrije_bron_weigert(self) -> None:
        self._open(self.naar.pk)

        with self.assertRaises(TableError):
            merge_tables(
                tenant=self.tenant, actor=self.user, van_id=self.van.pk, naar_id=self.naar.pk
            )

    def test_een_vrije_doeltafel_weigert(self) -> None:
        """Naar een lege tafel schuiven is verhuizen, niet samenvoegen."""
        order = self._open(self.van.pk)

        with self.assertRaises(TableError):
            merge_tables(
                tenant=self.tenant, actor=self.user, van_id=self.van.pk, naar_id=self.naar.pk
            )

        self.van.refresh_from_db()
        self.assertEqual(self.van.current_order_id, order.pk)

    def test_een_deelbetaling_op_de_bron_weigert(self) -> None:
        order_van = self._open(self.van.pk, qty=4)
        self._open(self.naar.pk)
        split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.van.pk,
            method="contant",
            amount=Decimal("2.00"),
        )

        with self.assertRaises(TableError):
            merge_tables(
                tenant=self.tenant, actor=self.user, van_id=self.van.pk, naar_id=self.naar.pk
            )

        order_van.refresh_from_db()
        self.assertNotEqual(order_van.status, "cancelled")
        self.assertEqual(order_van.lines.count(), 1)
        self.assertEqual(order_van.amount_paid, Decimal("2.00"))

    def test_een_deelbetaling_op_de_doeltafel_weigert(self) -> None:
        self._open(self.van.pk)
        self._open(self.naar.pk, qty=4)
        split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.naar.pk,
            method="contant",
            amount=Decimal("2.00"),
        )

        with self.assertRaises(TableError):
            merge_tables(
                tenant=self.tenant, actor=self.user, van_id=self.van.pk, naar_id=self.naar.pk
            )

    def test_een_bestelling_die_niet_meer_open_staat_weigert(self) -> None:
        order_van = self._open(self.van.pk)
        self._open(self.naar.pk)
        # Buiten de kassa om afgerond: de tafel moet vrijgegeven worden, niet
        # samengevoegd.
        Order.objects.filter(pk=order_van.pk).update(status="completed")

        with self.assertRaises(TableError):
            merge_tables(
                tenant=self.tenant, actor=self.user, van_id=self.van.pk, naar_id=self.naar.pk
            )

    def test_een_afgerekende_doeltafel_weigert(self) -> None:
        self._open(self.van.pk)
        order_naar = self._open(self.naar.pk)
        settle_table(tenant=self.tenant, actor=self.user, table_id=self.naar.pk, method="contant")
        order_naar.refresh_from_db()

        with self.assertRaises(TableError):
            merge_tables(
                tenant=self.tenant, actor=self.user, van_id=self.van.pk, naar_id=self.naar.pk
            )


class TafelSamenvoegenIsolatieTests(_TafelFixtureMixin, TwoTenantTestCase):
    """Een tafel van een andere bakkerij bestaat niet."""

    def test_samenvoegen_over_de_tenantgrens_weigert(self) -> None:
        [eigen] = save_floor_plan(tenant=self.tenant, actor=self.user, tafels=self._plan("Tafel 1"))
        vreemd = save_floor_plan(
            tenant=self.other_tenant, actor=self.other_user, tafels=self._plan("Tafel A")
        )[0]
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=eigen.pk, lines=self._lines()
        )

        with self.assertRaises(TableError):
            merge_tables(tenant=self.tenant, actor=self.user, van_id=eigen.pk, naar_id=vreemd.pk)

        eigen.refresh_from_db()
        self.assertEqual(eigen.current_order_id, order.pk)


class SamenvoegenMetLopendeBetalingTests(_TweeTafelsMixin, MadeFlowTestCase):
    """Samenvoegen mag niet terwijl er nog een betaling loopt.

    De annulering van de bronbestelling ruimt geen betalingen op: die route
    stuurt alleen mail en de dagomzet-correctie. Een openstaande QR blijft dus
    leven op een order die na de samenvoeging op nul staat. Betaalt de gast hem
    alsnog, dan landt het geld op een geannuleerde EUR 0-order terwijl de
    doeltafel het volle bedrag nog open heeft en de gast opnieuw betaalt.
    """

    def _pending(self, order: Order) -> Payment:
        return Payment.objects.create(
            order=order,
            amount=order.total,
            status="pending",
            method="ideal",
            mollie_payment_id=f"tr_{order.pk}",
        )

    def test_lopende_betaling_op_de_bron_weigert(self) -> None:
        order_van = self._open(self.van.pk)
        self._open(self.naar.pk)
        self._pending(order_van)

        with self.assertRaises(TableError):
            merge_tables(
                tenant=self.tenant, actor=self.user, van_id=self.van.pk, naar_id=self.naar.pk
            )

        order_van.refresh_from_db()
        self.assertNotEqual(order_van.status, "cancelled")
        self.assertEqual(order_van.lines.count(), 1)

    def test_lopende_betaling_op_de_doeltafel_weigert(self) -> None:
        self._open(self.van.pk)
        order_naar = self._open(self.naar.pk)
        self._pending(order_naar)

        with self.assertRaises(TableError):
            merge_tables(
                tenant=self.tenant, actor=self.user, van_id=self.van.pk, naar_id=self.naar.pk
            )

    def test_een_afgebroken_betaling_blokkeert_niet(self) -> None:
        """Alleen wat nog LOOPT telt; een afgebroken poging is geen bezwaar."""
        order_van = self._open(self.van.pk)
        betaling = self._pending(order_van)
        betaling.status = "cancelled"
        betaling.save(update_fields=["status"])
        self._open(self.naar.pk)

        merge_tables(tenant=self.tenant, actor=self.user, van_id=self.van.pk, naar_id=self.naar.pk)

        self.van.refresh_from_db()
        self.assertFalse(self.van.is_bezet)
