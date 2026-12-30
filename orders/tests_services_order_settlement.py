"""Tests: een niet-betaalde bestelling wordt pas afgerond na een afrekenkeuze."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.models import ActivityLog, Tenant
from core.test_base import MadeFlowTestCase
from orders.models import Invoice, NoRevenueReason, Order, OrderNoRevenue
from orders.models.no_revenue import DEFAULT_REASONS
from orders.services import order_settlement as settlement
from orders.services.order_status import InvalidTransitionError, OrderStatusService
from payments.models import Payment


class SettlementTestCase(MadeFlowTestCase):
    def _order(self, payment_method: str = "not_paid", **extra: Any) -> Order:
        fields: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "ready_pickup",
            "order_date": timezone.now(),
            "total": Decimal("12.50"),
            "payment_method": payment_method,
        }
        return Order.objects.create(**(fields | extra))

    def _complete(self, order: Order, via: str = "backoffice") -> Order:
        return OrderStatusService().transition(order, "completed", actor=self.user, via=via)


class NeedsSettlementTests(SettlementTestCase):
    def test_niet_betaald_zonder_iets_heeft_een_keuze_nodig(self) -> None:
        self.assertTrue(settlement.needs_settlement(self._order("not_paid")))
        self.assertTrue(settlement.needs_settlement(self._order("")))

    def test_wat_al_geregeld_is_heeft_geen_keuze_nodig(self) -> None:
        for betaalwijze in ("contant", "pin", "mollie", "bitcoin", "on_account"):
            with self.subTest(betaalwijze=betaalwijze):
                self.assertFalse(settlement.needs_settlement(self._order(betaalwijze)))
        self.assertFalse(settlement.needs_settlement(self._order(total=Decimal("0.00"))))
        self.assertFalse(settlement.needs_settlement(self._order(paid_via_split_parent=True)))
        self.assertFalse(settlement.needs_settlement(self._order(is_split_parent=True)))
        self.assertFalse(settlement.needs_settlement(self._order(import_reference="WOO-1")))

    def test_afrekenen_bij_afhalen_heeft_een_keuze_nodig_tot_het_afronden(self) -> None:
        """Een belofte is geen betaling; eenmaal afgerond staat hij al in de dagomzet."""
        self.assertTrue(settlement.needs_settlement(self._order("cod")))
        self.assertFalse(settlement.needs_settlement(self._order("cod", status="completed")))
        self.assertFalse(settlement.needs_settlement(self._order("cod", total=Decimal("0.00"))))
        betaald = self._order("cod")
        Payment.objects.create(order=betaald, status="paid", amount=betaald.total, method="ideal")
        self.assertFalse(settlement.needs_settlement(betaald))

    def test_betaald_of_gefactureerd_heeft_geen_keuze_nodig(self) -> None:
        betaald = self._order()
        Payment.objects.create(
            order=betaald, status="paid", amount=betaald.total, method="pointofsale"
        )
        self.assertFalse(settlement.needs_settlement(betaald))
        factuur = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="T-1",
            invoice_date=timezone.localdate(),
            due_date=timezone.localdate(),
            total_excl_vat=Decimal("11.47"),
            total_vat=Decimal("1.03"),
            total_incl_vat=Decimal("12.50"),
        )
        self.assertFalse(settlement.needs_settlement(self._order(invoice=factuur)))

    def test_bijbetaling_op_wijziging_telt_niet_als_afrekening(self) -> None:
        order = self._order()
        Payment.objects.create(
            order=order,
            status="paid",
            amount=Decimal("2.00"),
            method="ideal",
            purpose=Payment.PURPOSE_MODIFICATION,
        )
        self.assertTrue(settlement.needs_settlement(order))


class GuardTests(SettlementTestCase):
    def test_afronden_zonder_keuze_wordt_geweigerd(self) -> None:
        order = self._order()
        with self.assertRaisesMessage(InvalidTransitionError, "hoe deze bestelling is afgerekend"):
            self._complete(order)
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")

    def test_afrekenen_bij_afhalen_zonder_betaling_wordt_geweigerd(self) -> None:
        order = self._order("cod")
        with self.assertRaisesMessage(InvalidTransitionError, "hoe deze bestelling is afgerekend"):
            self._complete(order)

    def test_afrekenen_bij_afhalen_na_contant_wordt_afgerond_als_contant(self) -> None:
        order = self._order("cod")
        settlement.settle(order, settlement.CHOICE_CASH, actor=self.user)
        self.assertEqual(order.payment_method, "contant")
        self.assertEqual(self._complete(order).status, "completed")

    def test_afrekenen_bij_afhalen_als_geen_omzet_valt_buiten_de_dagomzet(self) -> None:
        """Blijft hij "cod" heten, dan telt de dagomzet hem na het afronden alsnog mee."""
        order = self._order("cod")
        settlement.settle(order, settlement.CHOICE_NO_REVENUE, actor=self.user, note="gift")
        self.assertEqual(order.payment_method, "not_paid")
        self.assertTrue(OrderNoRevenue.objects.filter(order=order).exists())
        self.assertEqual(self._complete(order).status, "completed")

    def test_webhook_gaat_door(self) -> None:
        self.assertEqual(self._complete(self._order(), via="webhook").status, "completed")


class SettleTests(SettlementTestCase):
    def test_contant_legt_een_betaling_vast_en_laat_afronden_toe(self) -> None:
        order = self._order()
        settlement.settle(order, settlement.CHOICE_CASH, actor=self.user)
        self.assertEqual(order.payment_method, "contant")
        betaling = order.payments.get()
        self.assertEqual(
            (betaling.method, betaling.status, betaling.amount), ("contant", "paid", order.total)
        )
        self.assertEqual(self._complete(order).status, "completed")

    def test_pin_legt_een_pinbetaling_vast(self) -> None:
        order = self._order()
        settlement.settle(order, settlement.CHOICE_PIN, actor=self.user)
        self.assertEqual(order.payment_method, "pin")

    def test_op_rekening_zet_de_betaalwijze_om(self) -> None:
        order = self._order()
        settlement.settle(order, settlement.CHOICE_ON_ACCOUNT, actor=self.user)
        self.assertEqual(order.payment_method, "on_account")
        self.assertFalse(order.payments.exists())
        self.assertEqual(self._complete(order).status, "completed")

    def test_geen_omzet_met_reden(self) -> None:
        order = self._order()
        reden = settlement.reasons_for(self.tenant).get(name="Gift")
        settlement.settle(order, settlement.CHOICE_NO_REVENUE, actor=self.user, reason=reden)
        vastgelegd = OrderNoRevenue.objects.get(order=order)
        self.assertEqual((vastgelegd.reason_label, vastgelegd.decided_by), ("Gift", self.user))
        self.assertEqual(order.payment_method, "not_paid")
        self.assertEqual(self._complete(order).status, "completed")

    def test_geen_omzet_met_alleen_een_toelichting(self) -> None:
        order = self._order()
        settlement.settle(
            order, settlement.CHOICE_NO_REVENUE, actor=self.user, note="  Proefbrood voor de buren "
        )
        self.assertEqual(OrderNoRevenue.objects.get(order=order).note, "Proefbrood voor de buren")

    def test_geen_omzet_zonder_reden_en_toelichting_wordt_geweigerd(self) -> None:
        order = self._order()
        with self.assertRaises(settlement.SettlementError):
            settlement.settle(order, settlement.CHOICE_NO_REVENUE, actor=self.user, note="  ")
        self.assertFalse(OrderNoRevenue.objects.exists())

    def test_reden_van_een_andere_bakkerij_of_uitgezet_wordt_geweigerd(self) -> None:
        andere = Tenant.objects.create(name="Andere Bakkerij", slug="andere")
        vreemd = NoRevenueReason.objects.create(tenant=andere, name="Gift")
        uit = NoRevenueReason.objects.create(tenant=self.tenant, name="Oud", is_active=False)
        for reden in (vreemd, uit):
            with self.subTest(reden=reden.pk), self.assertRaises(settlement.SettlementError):
                settlement.settle(
                    self._order(), settlement.CHOICE_NO_REVENUE, actor=self.user, reason=reden
                )

    def test_onbekende_keuze_en_tweede_keer_worden_geweigerd(self) -> None:
        order = self._order()
        with self.assertRaises(settlement.SettlementError):
            settlement.settle(order, "weet-niet", actor=self.user)
        settlement.settle(order, settlement.CHOICE_CASH, actor=self.user)
        with self.assertRaises(settlement.SettlementError):
            settlement.settle(order, settlement.CHOICE_CASH, actor=self.user)
        self.assertEqual(order.payments.count(), 1)

    def test_elke_keuze_staat_in_het_activiteitenlog(self) -> None:
        order = self._order()
        settlement.settle(order, settlement.CHOICE_ON_ACCOUNT, actor=self.user)
        log = ActivityLog.objects.get(action="order_settlement_chosen")
        self.assertEqual((log.target_id, log.changes["keuze"]), (order.pk, "on_account"))


class WaiveOnAccountTests(SettlementTestCase):
    """Een bestelling op rekening die nog niet gefactureerd is, kan een gift worden."""

    def test_op_rekening_zonder_factuur_mag_geen_omzet_worden(self) -> None:
        order = self._order("on_account", status="completed", completed_at=timezone.now())
        self.assertFalse(settlement.needs_settlement(order))
        self.assertTrue(settlement.can_waive_on_account(order))
        reden = settlement.reasons_for(self.tenant).get(name="Gift")
        settlement.settle(order, settlement.CHOICE_NO_REVENUE, actor=self.user, reason=reden)
        self.assertEqual(OrderNoRevenue.objects.get(order=order).reason_label, "Gift")
        self.assertEqual(order.payment_method, "on_account")
        self.assertNotIn(order, Order.objects.billable(self.tenant))
        self.assertFalse(settlement.can_waive_on_account(order))

    def test_op_rekening_kan_niet_contant_worden_via_deze_weg(self) -> None:
        order = self._order("on_account", status="completed", completed_at=timezone.now())
        with self.assertRaises(settlement.SettlementError):
            settlement.settle(order, settlement.CHOICE_CASH, actor=self.user)

    def test_gefactureerd_of_andere_betaalwijze_niet(self) -> None:
        factuur = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="T-9",
            invoice_date=timezone.localdate(),
            due_date=timezone.localdate(),
            total_excl_vat=Decimal("11.47"),
            total_vat=Decimal("1.03"),
            total_incl_vat=Decimal("12.50"),
        )
        self.assertFalse(
            settlement.can_waive_on_account(self._order("on_account", invoice=factuur))
        )
        self.assertFalse(settlement.can_waive_on_account(self._order("mollie")))
        self.assertFalse(settlement.can_waive_on_account(self._order("not_paid")))


class ReasonsTests(SettlementTestCase):
    def test_eerste_keer_krijgt_de_bakkerij_de_standaardlijst(self) -> None:
        namen = list(settlement.reasons_for(self.tenant).values_list("name", flat=True))
        self.assertEqual(namen, list(DEFAULT_REASONS))
        settlement.reasons_for(self.tenant)
        self.assertEqual(NoRevenueReason.objects.filter(tenant=self.tenant).count(), 5)

    def test_eigen_lijst_wordt_niet_aangevuld_en_uitgezette_reden_valt_weg(self) -> None:
        NoRevenueReason.objects.create(tenant=self.tenant, name="Proeverij")
        NoRevenueReason.objects.create(tenant=self.tenant, name="Oud", is_active=False)
        namen = list(settlement.reasons_for(self.tenant).values_list("name", flat=True))
        self.assertEqual(namen, ["Proeverij"])
