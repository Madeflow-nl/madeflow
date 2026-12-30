"""Verschil terugstorten na het verlagen van een betaalde bestelling (service)."""

from __future__ import annotations

from decimal import Decimal
from itertools import count
from typing import Any
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.models.audit_log import AuditLog
from core.test_base import TwoTenantTestCase
from orders.forms_refund_difference import RefundDifferenceForm
from orders.models import Order
from orders.services.audit import log_verschil_terugstorten
from orders.services.verschil_terugstorten import (
    SOORT_VERSCHIL,
    VerschilError,
    VerschilGewijzigdError,
    kan_via_mollie,
    stort_verschil_terug,
    terug_te_storten,
    verschil_context,
)
from payments.models import Payment, Refund


def _mollie(fail_on: set[str] | None = None) -> MagicMock:
    """Nep-MollieClient: elke refund krijgt een re_-id en status pending."""
    ids = count(1)
    client = MagicMock()

    def get(payment_id: str) -> MagicMock:
        payment = MagicMock()
        payment.refunds.list.return_value = []

        def create(body: dict[str, Any], idempotency_key: str = "") -> MagicMock:
            if fail_on and payment_id in fail_on:
                raise ValueError("provider niet bereikbaar")
            refund = MagicMock()
            refund.id = f"re_test{next(ids)}"
            refund.status = "pending"
            return refund

        payment.refunds.create.side_effect = create
        return payment

    client.payments.get.side_effect = get
    return client


class VerschilTerugstortenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_local_refund_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.order = self._order(self.tenant, total="21.50")
        self.betaling = Payment.objects.create(
            order=self.order, status="paid", amount=Decimal("28.50"), mollie_payment_id="tr_een"
        )

    def _order(self, tenant: Any, *, total: str) -> Order:
        customer = self.customer if tenant == self.tenant else self.other_customer
        return Order.objects.create(
            tenant=tenant,
            customer=customer,
            order_date=timezone.now(),
            total=Decimal(total),
            payment_method="mollie",
            status="ready_pickup",
        )

    def _stort(self, bedrag: str, fail_on: set[str] | None = None) -> Any:
        with patch("payments.refund_service.MollieClient", return_value=_mollie(fail_on)):
            return stort_verschil_terug(self.order, Decimal(bedrag), door=self.user)

    def test_verschil_is_betaald_min_totaal(self) -> None:
        self.assertEqual(terug_te_storten(self.order), Decimal("7.00"))
        self.assertTrue(kan_via_mollie(self.order))

    def test_lopende_en_gelukte_refunds_tellen_mee_mislukte_niet(self) -> None:
        Refund.objects.create(payment=self.betaling, amount=Decimal("2.00"), status="refunded")
        Refund.objects.create(payment=self.betaling, amount=Decimal("1.00"), status="failed")
        self.assertEqual(terug_te_storten(self.order), Decimal("5.00"))
        Refund.objects.create(payment=self.betaling, amount=Decimal("5.00"), status="pending")
        self.assertEqual(terug_te_storten(self.order), Decimal("0"))

    def test_nooit_negatief_bij_verhogen(self) -> None:
        self.order.total = Decimal("30.00")
        self.order.save(update_fields=["total"])
        self.assertEqual(terug_te_storten(self.order), Decimal("0"))
        self.assertEqual(
            verschil_context(self.order),
            {
                "terug_te_storten": Decimal("0"),
                "kan_via_mollie": False,
                "teruggestort": Decimal("0"),
            },
        )

    def test_een_betaling_stort_precies_het_verschil_en_laat_de_bestelling_staan(self) -> None:
        resultaat = self._stort("7.00")
        self.assertEqual(resultaat.mislukt, Decimal("0"))
        refund = Refund.objects.get(payment=self.betaling)
        self.assertEqual(refund.amount, Decimal("7.00"))
        self.assertEqual(refund.metadata["soort"], SOORT_VERSCHIL)
        self.assertEqual(refund.mollie_refund_id, "re_test1")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "ready_pickup")
        self.assertIsNone(self.order.refunded_at)
        log = AuditLog.objects.get(action="verschil_terugstorten", target_id=self.order.pk)
        self.assertEqual(log.field_changes["bedrag"], "7.00")
        self.assertEqual(log.actor_user, self.user)

    def test_verdeelt_over_twee_betalingen_nieuwste_eerst(self) -> None:
        bij = Payment.objects.create(
            order=self.order, status="paid", amount=Decimal("3.00"), mollie_payment_id="tr_bij"
        )
        self.order.total = Decimal("23.50")  # betaald 31,50 -> verschil 8,00
        self.order.save(update_fields=["total"])
        resultaat = self._stort("8.00")
        self.assertEqual(resultaat.mislukt, Decimal("0"))
        self.assertEqual(Refund.objects.get(payment=bij).amount, Decimal("3.00"))
        self.assertEqual(Refund.objects.get(payment=self.betaling).amount, Decimal("5.00"))

    def test_tweede_deel_mislukt_eerste_blijft_staan(self) -> None:
        Payment.objects.create(
            order=self.order, status="paid", amount=Decimal("3.00"), mollie_payment_id="tr_bij"
        )
        self.order.total = Decimal("23.50")
        self.order.save(update_fields=["total"])
        resultaat = self._stort("8.00", fail_on={"tr_een"})
        self.assertEqual([r.amount for r in resultaat.refunds], [Decimal("3.00")])
        self.assertEqual(resultaat.mislukt, Decimal("5.00"))
        self.assertIn("provider niet bereikbaar", resultaat.fout)
        self.assertEqual(terug_te_storten(self.order), Decimal("5.00"))

    def test_eerste_deel_mislukt_geeft_fout(self) -> None:
        with self.assertRaises(VerschilError):
            self._stort("7.00", fail_on={"tr_een"})
        self.assertEqual(terug_te_storten(self.order), Decimal("7.00"))

    def test_afwijkend_bedrag_wordt_geweigerd_zonder_mollie(self) -> None:
        with patch("payments.refund_service.MollieClient") as client:
            with self.assertRaises(VerschilGewijzigdError):
                stort_verschil_terug(self.order, Decimal("8.00"), door=self.user)
            client.assert_not_called()
        self.assertFalse(Refund.objects.exists())

    def test_dubbel_klikken_stort_niet_twee_keer(self) -> None:
        self._stort("7.00")
        with self.assertRaises(VerschilGewijzigdError):
            self._stort("7.00")
        self.assertEqual(Refund.objects.count(), 1)

    def test_pin_en_contant_niet_via_mollie(self) -> None:
        self.betaling.method = "pointofsale"
        self.betaling.save(update_fields=["method"])
        self.assertEqual(terug_te_storten(self.order), Decimal("7.00"))
        self.assertFalse(kan_via_mollie(self.order))
        with self.assertRaises(VerschilError):
            self._stort("7.00")

    def test_zonder_mollie_sleutel_geen_call(self) -> None:
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        self.order.refresh_from_db()
        self.assertFalse(kan_via_mollie(self.order))
        with self.assertRaises(VerschilError):
            self._stort("7.00")
        self.assertFalse(Refund.objects.exists())

    def test_andere_tenant_ziet_de_order_niet(self) -> None:
        andere = self._order(self.other_tenant, total="1.00")
        with self.assertRaises(Order.DoesNotExist):
            Order.objects.for_tenant(self.tenant).get(pk=andere.pk)
        # De service herlaadt altijd binnen de eigen tenant van de order.
        self.assertEqual(terug_te_storten(andere), Decimal("0"))


class LogVerschilTerugstortenTests(TwoTenantTestCase):
    def test_audit_regel_noemt_bedrag_delen_en_mislukt_deel(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("1.00"),
        )
        log = log_verschil_terugstorten(
            order,
            bedrag=Decimal("8.00"),
            refunds=[{"payment_id": 1, "bedrag": "3.00"}],
            mislukt=Decimal("5.00"),
            actor_user=self.user,
        )
        self.assertEqual(log.action, "verschil_terugstorten")
        self.assertEqual(log.tenant_id, self.tenant.pk)
        self.assertEqual(log.field_changes["mislukt"], "5.00")


class RefundDifferenceFormTests(TwoTenantTestCase):
    def test_positief_bedrag_met_twee_decimalen(self) -> None:
        self.assertTrue(RefundDifferenceForm({"bedrag": "7.00"}).is_valid())
        self.assertFalse(RefundDifferenceForm({"bedrag": "0"}).is_valid())
        self.assertFalse(RefundDifferenceForm({"bedrag": "7.001"}).is_valid())
        self.assertFalse(RefundDifferenceForm({}).is_valid())


class BondeelTerugstortenTests(TwoTenantTestCase):
    """Koude blik trein, middel 1: een bondeel gaat nooit als geld terug."""

    def _met_bon(self, totaal: str) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal(totaal),
        )
        Payment.objects.create(
            order=order,
            status="paid",
            amount=Decimal("10.00"),
            mollie_payment_id=f"tr_bon{order.pk}",
        )
        Payment.objects.create(
            order=order, status="paid", amount=Decimal("10.00"), method="cadeaubon"
        )
        return order

    def test_terug_is_hooguit_het_geld_de_bon_telt_eerst_mee(self) -> None:
        for totaal, terug in (("20.00", "0"), ("15.00", "5.00"), ("5.00", "10.00"), ("0", "10.00")):
            with self.subTest(totaal=totaal):
                order = self._met_bon(totaal)
                self.assertEqual(terug_te_storten(order), Decimal(terug))

    def test_teruggezet_bondeel_telt_niet_meer(self) -> None:
        order = self._met_bon("5.00")
        bon = order.payments.get(method="cadeaubon")
        Refund.objects.create(
            payment=bon,
            mollie_refund_id=None,
            amount=Decimal("10.00"),
            status=Refund.STATUS_REFUNDED,
            metadata={"method": "cadeaubon"},
        )
        self.assertEqual(terug_te_storten(order), Decimal("5.00"))
