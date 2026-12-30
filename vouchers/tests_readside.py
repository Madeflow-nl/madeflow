"""Een met een cadeaubon betaalde bestelling leest overal als betaald, met de juiste naam."""

from __future__ import annotations

from decimal import Decimal

from django.utils.translation import override

from core.test_base import MadeFlowTestCase
from kassa.services.betaalde_delen import betaalde_delen
from orders.forms import OrderCreateForm
from orders.models import Order
from orders.services.receipt import build_receipt_context
from payments.counter_payment_service import record_counter_split_payment
from vouchers.services.redemption import redeem_voucher
from vouchers.tests_hulp import maak_bon, maak_product, open_rekening, zet_bonnen_aan

CODE = "7K2M-9XQP-4HTD"


class CadeaubonLeeskantTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        zet_bonnen_aan(self.tenant)
        coupe = maak_product(self.tenant, self.price_category, self.vat_laag)
        self.order = open_rekening(self.tenant, [{"product_id": coupe.pk, "quantity": 2}])
        maak_bon(self.tenant, CODE, "25.00")

    def _betaald_met_bon(self) -> Order:
        redeem_voucher(order=self.order, code=CODE)
        return Order.objects.get(pk=self.order.pk)

    def test_helemaal_met_een_bon_betaald_leest_als_betaald(self) -> None:
        order = self._betaald_met_bon()
        self.assertTrue(order.is_paid)
        self.assertEqual(order.packing_slip_payment_text, "Betaald")

    def test_betaalwijze_heet_cadeaubon_voor_medewerker_en_klant(self) -> None:
        order = self._betaald_met_bon()
        self.assertEqual(order.get_payment_method_display(), "Cadeaubon")
        self.assertEqual(order.klant_betaalwijze_label, "Cadeaubon")
        with override("en"):
            self.assertEqual(order.klant_betaalwijze_label, "Gift voucher")

    def test_bon_noemt_de_cadeaubon_als_betaalwijze(self) -> None:
        order = self._betaald_met_bon()
        self.assertEqual(build_receipt_context(order)["payment_label"], "Cadeaubon")

    def test_bon_plus_pin_noemt_beide_delen_op_de_bon(self) -> None:
        redeem_voucher(order=self.order, code=CODE, amount=Decimal("10.00"))
        rest = self.order.total - Decimal("10.00")
        record_counter_split_payment(order=self.order, method="pin", amount=rest)
        order = Order.objects.get(pk=self.order.pk)
        label = build_receipt_context(order)["payment_label"]
        self.assertIn("Cadeaubon 10,00", label)
        self.assertIn("Pin", label)

    def test_groene_strook_toont_het_bondeel_als_cadeaubon(self) -> None:
        redeem_voucher(order=self.order, code=CODE, amount=Decimal("10.00"))
        order = Order.objects.get(pk=self.order.pk)
        self.assertEqual(
            betaalde_delen(order), [{"soort": "cadeaubon", "bedrag": "10.00", "naam": ""}]
        )

    def test_backoffice_kan_cadeaubon_niet_als_betaalwijze_kiezen(self) -> None:
        geweigerd = OrderCreateForm({"payment_method": "cadeaubon"}, tenant=self.tenant)
        geweigerd.is_valid()
        self.assertIn("payment_method", geweigerd.errors)
        toegestaan = OrderCreateForm({"payment_method": "on_account"}, tenant=self.tenant)
        toegestaan.is_valid()
        self.assertNotIn("payment_method", toegestaan.errors)
