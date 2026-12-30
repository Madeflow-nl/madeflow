"""Buitendeur van de cadeaubon aan de kassa."""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from kassa.serializers_cadeaubon import CadeaubonInwisselenSerializer, CadeaubonSaldoSerializer


class CadeaubonSerializerTests(SimpleTestCase):
    def test_saldo_vraagt_een_code(self) -> None:
        self.assertTrue(CadeaubonSaldoSerializer(data={"code": " 7k2m-9xqp-4htd "}).is_valid())
        self.assertFalse(CadeaubonSaldoSerializer(data={}).is_valid())
        self.assertFalse(CadeaubonSaldoSerializer(data={"code": ""}).is_valid())
        self.assertFalse(CadeaubonSaldoSerializer(data={"code": "X" * 41}).is_valid())

    def test_inwisselen_zonder_bedrag_mag(self) -> None:
        s = CadeaubonInwisselenSerializer(data={"table_id": 3, "code": "7K2M-9XQP-4HTD"})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertIsNone(s.validated_data.get("amount"))

    def test_inwisselen_met_bedrag(self) -> None:
        s = CadeaubonInwisselenSerializer(
            data={"table_id": 3, "code": "7K2M-9XQP-4HTD", "amount": "10.00"}
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["amount"], Decimal("10.00"))

    def test_inwisselen_weigert_nul_negatief_en_een_ontbrekende_tafel(self) -> None:
        for data in (
            {"table_id": 3, "code": "7K2M-9XQP-4HTD", "amount": "0"},
            {"table_id": 3, "code": "7K2M-9XQP-4HTD", "amount": "-1"},
            {"code": "7K2M-9XQP-4HTD"},
            {"table_id": 0, "code": "7K2M-9XQP-4HTD"},
            {"table_id": 3},
        ):
            with self.subTest(data=data):
                self.assertFalse(CadeaubonInwisselenSerializer(data=data).is_valid())

    def test_inwisselen_op_een_afhaalbestelling(self) -> None:
        s = CadeaubonInwisselenSerializer(data={"order_id": 7, "code": "7K2M-9XQP-4HTD"})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["order_id"], 7)

    def test_inwisselen_weigert_tafel_en_afhaalbestelling_tegelijk(self) -> None:
        s = CadeaubonInwisselenSerializer(
            data={"table_id": 3, "order_id": 7, "code": "7K2M-9XQP-4HTD"}
        )
        self.assertFalse(s.is_valid())

    def test_saldo_met_afhaalbestelling(self) -> None:
        s = CadeaubonSaldoSerializer(data={"code": "7K2M-9XQP-4HTD", "order_id": 7})
        self.assertTrue(s.is_valid(), s.errors)
