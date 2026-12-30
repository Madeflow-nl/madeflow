"""Bonnen van een CCV-pin worden bewaard en blijven staan (CCV_8, dossiercases M1A en M3A)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import patch

from django.db import connection, transaction
from django.db.utils import DatabaseError

from kassa.tests_pin_ccv import CcvKassaFixture
from payments.models import Payment, PinReceipt, PinReceiptImmutable
from payments.pin_receipts import (
    ReceiptData,
    latest_receipt_for_terminal,
    receipt_for_payment,
    store_pin_receipt,
)


class BonBewarenTests(CcvKassaFixture):
    def bon(self, payment: Payment) -> PinReceipt:
        return PinReceipt.objects.get(payment_id=payment.pk)

    def test_gelukte_pin_bewaart_de_bonnen_en_de_vlaggen_een_keer(self) -> None:
        payment = self.gestart("20.00")
        self.assertEqual(self.status(payment), "paid")

        bon = self.bon(payment)

        self.assertIn("KLANTBON", bon.customer_receipt)
        self.assertIn("WINKELBON", bon.merchant_receipt)
        self.assertTrue(bon.print_customer_receipt)
        self.assertEqual((bon.tenant_id, bon.provider), (self.tenant.pk, "ccv"))
        self.assertEqual(bon.provider_reference, payment.pos_reference)
        self.assertEqual(bon.terminal_id, "T-0001")

    def test_tien_keer_opnieuw_lezen_maakt_geen_tweede_bon(self) -> None:
        from payments.terminal_providers import provider_for_payment

        payment = self.gestart("20.00")
        self.status(payment)
        provider = provider_for_payment(payment)
        assert provider is not None

        for _ in range(10):
            provider.read(self.tenant, payment)

        self.assertEqual(PinReceipt.objects.filter(payment_id=payment.pk).count(), 1)

    def test_geweigerde_pin_bewaart_de_klantbon_met_niet_vanzelf_afdrukken(self) -> None:
        payment = self.gestart("5.00")
        self.assertEqual(self.status(payment), "failed")

        bon = self.bon(payment)

        self.assertIn("KLANTBON", bon.customer_receipt)
        self.assertFalse(bon.print_customer_receipt)

    def test_lopende_pin_heeft_nog_geen_bon(self) -> None:
        payment = self.gestart("11.00")
        self.assertEqual(self.status(payment), "waiting")

        self.assertFalse(PinReceipt.objects.filter(payment_id=payment.pk).exists())

    def test_bewaren_kost_een_insert_en_geen_lezing_vooraf(self) -> None:
        payment = self.gestart("11.00")
        data = ReceiptData(customer_receipt="VERZONNEN BON")

        with self.assertNumQueries(1):
            store_pin_receipt(
                tenant=self.tenant, payment=payment, provider="ccv", reference="R", data=data
            )

    def test_antwoord_zonder_bontekst_bewaart_niets_en_breekt_niets(self) -> None:
        payment = self.gestart("11.00")

        with self.assertNumQueries(0):
            store_pin_receipt(
                tenant=self.tenant,
                payment=payment,
                provider="ccv",
                reference="R",
                data=ReceiptData(),
            )

    def test_mislukt_bewaren_breekt_het_landen_niet(self) -> None:
        payment = self.gestart("20.00")

        with patch.object(PinReceipt.objects, "bulk_create", side_effect=DatabaseError("stuk")):
            self.assertEqual(self.status(payment), "paid")

        self.assertEqual(payment.status, "paid")

    def test_de_bontekst_komt_in_geen_log(self) -> None:
        payment = self.gestart("20.00")

        with (
            patch.object(PinReceipt.objects, "bulk_create", side_effect=DatabaseError("stuk")),
            self.assertLogs(level="DEBUG") as logs,
        ):
            self.status(payment)

        alles = "\n".join(logs.output)
        self.assertIn("pin_receipt_store_failed", alles)
        self.assertNotIn("KLANTBON", alles)
        self.assertNotIn("WINKELBON", alles)
        self.assertNotIn("KLANTBON", repr(ReceiptData(customer_receipt="KLANTBON")))


class BonBlijftStaanTests(CcvKassaFixture):
    def setUp(self) -> None:
        super().setUp()
        self.payment = self.gestart("20.00")
        self.status(self.payment)
        self.bon = PinReceipt.objects.get(payment_id=self.payment.pk)

    def test_wijzigen_en_verwijderen_wordt_door_het_model_geweigerd(self) -> None:
        self.bon.customer_receipt = "vervalst"
        with self.assertRaises(PinReceiptImmutable):
            self.bon.save()
        with self.assertRaises(PinReceiptImmutable):
            self.bon.delete()
        with self.assertRaises(PinReceiptImmutable):
            PinReceipt.objects.filter(pk=self.bon.pk).update(customer_receipt="vervalst")
        with self.assertRaises(PinReceiptImmutable):
            PinReceipt.objects.filter(pk=self.bon.pk).delete()

    def test_de_database_weigert_een_update_buiten_het_model_om(self) -> None:
        tabel = PinReceipt._meta.db_table
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                f"UPDATE {tabel} SET customer_receipt = %s WHERE id = %s",  # noqa: S608
                ["vervalst", self.bon.pk],
            )

        self.assertIn("KLANTBON", PinReceipt.objects.get(pk=self.bon.pk).customer_receipt)

    def test_de_bon_is_na_een_nieuwe_lezing_uit_de_database_terug_te_vinden(self) -> None:
        self.ccv.advance(timedelta(hours=2))

        opnieuw = receipt_for_payment(self.tenant, self.payment.pk)

        assert opnieuw is not None
        self.assertEqual(opnieuw.pk, self.bon.pk)
        self.assertEqual(opnieuw.customer_receipt, self.bon.customer_receipt)

    def test_andere_bakkerij_leest_deze_bon_niet(self) -> None:
        self.assertIsNone(receipt_for_payment(self.other_tenant, self.payment.pk))
        self.assertIsNone(latest_receipt_for_terminal(self.other_tenant, "T-0001"))

    def test_laatste_bon_per_terminal(self) -> None:
        tweede = self.gestart("20.00")
        self.status(tweede)

        laatste = latest_receipt_for_terminal(self.tenant, "T-0001")

        assert laatste is not None
        self.assertEqual(laatste.payment_id, tweede.pk)
        self.assertIsNone(latest_receipt_for_terminal(self.tenant, ""))
        self.assertIsNone(latest_receipt_for_terminal(self.tenant, "T-9999"))

    def test_wissen_van_de_bakkerij_neemt_de_bonnen_mee(self) -> None:
        self.assertEqual(self.bon.tenant_id, self.tenant.pk)
        veld: Any = PinReceipt._meta.get_field("tenant")
        self.assertFalse(veld.db_constraint)
        self.assertEqual(veld.remote_field.on_delete.__name__, "CASCADE")
