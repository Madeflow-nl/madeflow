"""Cadeaubon op een tafel of balierekening: saldo, inwisselen, afronden, weigeren."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from core.test_base import TwoTenantTestCase
from kassa.models import Table
from kassa.services.balierekening import open_balierekening
from kassa.services.cadeaubon import VoucherError, cadeaubon_saldo, wissel_cadeaubon_in
from kassa.services.kassa_korting_quote import STATUS_CADEAUBON, quote_kassa_code
from kassa.services.tafelplan import TableError, split_pay_table
from orders.models import Order
from payments.models import Payment
from vouchers.models import GiftVoucher
from vouchers.tests_hulp import maak_bon, maak_product, zet_bonnen_aan

CODE = "7K2M-9XQP-4HTD"
D = Decimal


class CadeaubonAanDeKassaTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        zet_bonnen_aan(self.tenant)
        self.coupe = maak_product(self.tenant, self.price_category, self.vat_laag)
        self.regels = [{"product_id": self.coupe.pk, "quantity": 2}]
        self.bon = maak_bon(self.tenant, CODE, "25.00")
        self.tafel = open_balierekening(
            tenant=self.tenant, actor=self.user, lines=self.regels, idempotency_key=uuid4()
        )
        self.order = Order.objects.get(pk=self.tafel.current_order_id or 0)

    def _wissel(self, **kwargs: object) -> dict[str, object]:
        return wissel_cadeaubon_in(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, code=CODE, **kwargs  # type: ignore[arg-type]
        )

    def test_saldo_toont_bedrag_en_laatste_vier_tekens(self) -> None:
        self.assertEqual(
            cadeaubon_saldo(tenant=self.tenant, code="7k2m 9xqp 4htd"),
            {
                "saldo": "25.00",
                "bon": "4HTD",
                "geldig_tot": None,
                "tarief": None,
                "max_bedrag": None,
            },
        )

    def test_saldo_van_een_bon_van_een_andere_bakkerij_is_onbekend(self) -> None:
        zet_bonnen_aan(self.other_tenant)
        with self.assertRaises(VoucherError):
            cadeaubon_saldo(tenant=self.other_tenant, code=CODE)

    def test_bon_dekt_alles_rondt_de_verkoop_af_en_ruimt_de_balierekening_op(self) -> None:
        uitkomst = self._wissel()
        self.assertTrue(uitkomst["klaar"])
        self.assertEqual(uitkomst["betaald"], str(self.order.total))
        self.assertEqual(uitkomst["bon_saldo"], str(D("25.00") - self.order.total))
        self.assertEqual(uitkomst["bon"], "4HTD")
        order = Order.objects.get(pk=self.order.pk)
        self.assertEqual((order.status, order.payment_method), ("completed", "cadeaubon"))
        self.assertFalse(order.at_open_table)
        self.assertIsNone(Table.objects.get(pk=self.tafel.pk).current_order_id)

    def test_bon_dekt_een_deel_en_de_rest_gaat_contant(self) -> None:
        uitkomst = self._wissel(amount=D("10.00"))
        self.assertFalse(uitkomst["klaar"])
        self.assertEqual(uitkomst["openstaand"], str(self.order.total - D("10.00")))
        self.assertNotEqual(Order.objects.get(pk=self.order.pk).status, "completed")
        klaar = split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="contant",
            amount=self.order.total - D("10.00"),
        )
        self.assertTrue(klaar["klaar"])
        self.assertEqual(Order.objects.get(pk=self.order.pk).payment_method, "contant")

    def test_tafel_van_een_andere_bakkerij_bestaat_niet(self) -> None:
        zet_bonnen_aan(self.other_tenant)
        maak_bon(self.other_tenant, CODE, "25.00")
        with self.assertRaises(TableError):
            wissel_cadeaubon_in(
                tenant=self.other_tenant, actor=self.other_user, table_id=self.tafel.pk, code=CODE
            )
        self.assertFalse(Payment.objects.filter(order=self.order).exists())

    def test_onbekende_bon_laat_de_rekening_ongemoeid(self) -> None:
        with self.assertRaises(VoucherError):
            wissel_cadeaubon_in(
                tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, code="R3WN-6GJC-8VYA"
            )
        self.assertEqual(Order.objects.get(pk=self.order.pk).outstanding_balance, self.order.total)

    def test_afgeronde_rekening_weigert(self) -> None:
        self._wissel()
        with self.assertRaises(TableError):
            self._wissel()
        self.assertEqual(
            GiftVoucher.objects.get(pk=self.bon.pk).balance, D("25.00") - self.order.total
        )

    def test_boncode_in_het_actiecodeveld_wordt_herkend_als_cadeaubon(self) -> None:
        quote = quote_kassa_code(self.tenant, code=CODE, lines=self.regels, payment_method="pin")
        self.assertEqual(quote.status, STATUS_CADEAUBON)
        self.assertIn("cadeaubon", quote.message)

    def test_boncode_is_voor_een_bakkerij_zonder_cadeaubonnen_een_onbekende_actiecode(self) -> None:
        quote = quote_kassa_code(self.other_tenant, code=CODE, lines=[], payment_method="pin")
        self.assertEqual(quote.status, "onbekend")

    def test_scherm_krijgt_welke_producten_en_knoppen_een_cadeaubon_zijn(self) -> None:
        from core.constants import GIFT_VOUCHER_LEDGER_CATEGORY
        from kassa.services.cadeaubon import bonregels_voor_kassa
        from orders.models import FreeLinePreset
        from vouchers.tests_hulp import maak_bonproduct

        bonproduct = maak_bonproduct(self.tenant, self.price_category, "25.00")
        assert bonproduct.vat_category is not None
        knop = FreeLinePreset.objects.create(
            tenant=self.tenant,
            name="Cadeaubon",
            vat_category=bonproduct.vat_category,
            ledger_category=GIFT_VOUCHER_LEDGER_CATEGORY,
        )
        self.assertEqual(
            bonregels_voor_kassa(self.tenant), {"producten": [bonproduct.pk], "knoppen": [knop.pk]}
        )
        with self.assertNumQueries(0):
            self.assertEqual(
                bonregels_voor_kassa(self.other_tenant), {"producten": [], "knoppen": []}
            )
