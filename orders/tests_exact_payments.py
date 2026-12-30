"""Ontvangsten op facturen naar Exact: kasboeking op de klant, kenmerk, nooit dubbel (PLAN_EXACT_KASBOEK)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch
from urllib.parse import unquote

from django.core.cache import cache

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.models.invoice_receipt import RECEIPT_NUMBER_BASE
from orders.services.providers import exact_daily_revenue, exact_month_check, exact_setup
from orders.services.providers.exact_daily_revenue import READ_PROOF_KEY
from orders.services.providers.exact_payments import build_receipt, push_receipt
from orders.tests_exact_fixtures import (
    DIVISION,
    GL,
    GUID_A,
    GUID_B,
    FakeResponse,
    attach_token_chain,
    rows_as_results,
    with_setup,
)

_REQ = "orders.services.providers.exact_client.requests.request"
SALES_ENTRY = "33333333-aaaa-4bbb-8ccc-000000000001"
NUMBER = RECEIPT_NUMBER_BASE + 7

PAYMENT: dict[str, Any] = {
    "entry_number": NUMBER,
    "kind": "payment",
    "group": "mollie",
    "amount": Decimal("109.00"),
    "money_date": date(2027, 3, 20),
    "source_ref": "tr_test1",
    "invoice_number": "MF-2027-0412",
    "is_credit_note": False,
    "sales_entry_id": SALES_ENTRY,
}


def _posted(entry_id: str = GUID_B) -> FakeResponse:
    return FakeResponse(201, {"d": {"EntryID": entry_id, "EntryNumber": NUMBER}})


class ReceiptBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True, credentials={"division": DIVISION}
        )
        attach_token_chain(self.config)
        with_setup(self.config)
        cache.set(f"{READ_PROOF_KEY}{DIVISION}", True)
        self.addCleanup(cache.delete, f"{READ_PROOF_KEY}{DIVISION}")


MARK = f"[MFO {NUMBER}]"


class BuildReceiptTests(ReceiptBase):
    def test_debiteur_de_kas_in_en_online_de_kas_weer_uit(self) -> None:
        entry = build_receipt(self.config, PAYMENT, customer=GUID_A, debtors=GL["1300"])

        self.assertEqual(set(entry), {"JournalCode", "CashEntryLines"})
        self.assertEqual(entry["JournalCode"], "10")
        debtor, out = entry["CashEntryLines"]
        self.assertEqual((debtor["GLAccount"], debtor["AmountFC"]), (GL["1300"], "109.00"))
        self.assertEqual((debtor["Account"], debtor["OurRef"]), (GUID_A, 27000412))
        self.assertEqual((out["GLAccount"], out["AmountFC"]), (GL["1295"], "-109.00"))
        self.assertNotIn("Account", out)
        self.assertEqual(debtor["Date"], "2027-03-20T00:00:00")
        self.assertEqual(debtor["Description"], f"Ontvangst MF-2027-0412 tr_test1 {MARK}")

    def test_contant_op_een_factuur_blijft_in_de_kas(self) -> None:
        for group in ("contant", "contant@7"):
            with self.subTest(group=group):
                lines = build_receipt(
                    self.config, PAYMENT | {"group": group}, customer=GUID_A, debtors=GL["1300"]
                )["CashEntryLines"]
                self.assertEqual(
                    [(ln["GLAccount"], ln["AmountFC"]) for ln in lines], [(GL["1300"], "109.00")]
                )

    def test_storno_is_dezelfde_boeking_met_omgekeerd_teken(self) -> None:
        storno = PAYMENT | {"kind": "chargeback", "amount": Decimal("-109.00")}
        debtor, out = build_receipt(self.config, storno, customer=GUID_A, debtors=GL["1300"])[
            "CashEntryLines"
        ]
        self.assertEqual((debtor["AmountFC"], out["AmountFC"]), ("-109.00", "109.00"))
        self.assertTrue(debtor["Description"].startswith("Storno "))

    def test_terugbetaling_op_creditnota_verwijst_naar_het_creditnummer(self) -> None:
        refund = PAYMENT | {
            "kind": "refund",
            "amount": Decimal("-10.00"),
            "invoice_number": "CN-2027-0003",
            "is_credit_note": True,
        }
        debtor = build_receipt(self.config, refund, customer=GUID_A, debtors=GL["1300"])[
            "CashEntryLines"
        ][0]
        self.assertEqual(debtor["OurRef"], 27500003)

    def test_lange_omschrijving_houdt_het_kenmerk_heel(self) -> None:
        lang = PAYMENT | {"source_ref": "tr_" + "x" * 80}
        debtor = build_receipt(self.config, lang, customer=GUID_A, debtors=GL["1300"])[
            "CashEntryLines"
        ][0]
        self.assertLessEqual(len(debtor["Description"]), 60)
        self.assertTrue(debtor["Description"].endswith(MARK))

    def test_geen_rekening_voor_de_betaalwijze_is_een_fout(self) -> None:
        with self.assertRaisesMessage(AccountingSyncError, "betaalwijze 'bitcoin'"):
            build_receipt(
                self.config, PAYMENT | {"group": "bitcoin"}, customer=GUID_A, debtors=GL["1300"]
            )

    def test_nummer_buiten_de_ontvangstreeks_wordt_geweigerd(self) -> None:
        for number in (27000412, RECEIPT_NUMBER_BASE - 1, 100_000_000):
            with self.subTest(number=number), self.assertRaises(AccountingSyncError):
                build_receipt(
                    self.config,
                    PAYMENT | {"entry_number": number},
                    customer=GUID_A,
                    debtors=GL["1300"],
                )


def _found_lines(entry_id: str = GUID_B) -> list[dict[str, Any]]:
    return [
        {"EntryID": entry_id, "GLAccount": GL["1300"], "AmountFC": 109, "AmountVATFC": None,
         "VATCode": None, "Date": "/Date(1805500800000)/", "Description": f"x {MARK}"},
    ]  # fmt: skip


class PushReceiptTests(ReceiptBase):
    @patch(_REQ)
    def test_klant_uit_de_verkoopboeking_en_een_kasboeking(self, req: MagicMock) -> None:
        req.side_effect = [
            rows_as_results([{"EntryID": SALES_ENTRY, "Customer": GUID_A}]),
            rows_as_results([]),
            _posted(),
        ]

        self.assertEqual(push_receipt(self.config, PAYMENT), GUID_B)

        self.assertIn(f"EntryID eq guid'{SALES_ENTRY}'", unquote(req.call_args_list[0].args[1]))
        self.assertIn(f"substringof('{MARK}',Description)", unquote(req.call_args_list[1].args[1]))
        self.assertIn("financialtransaction/CashEntries", req.call_args.args[1])
        payload = req.call_args.kwargs["json"]
        self.assertEqual(payload["CashEntryLines"][0]["Account"], GUID_A)
        self.assertEqual(payload["CashEntryLines"][0]["GLAccount"], GL["1300"])

    @patch(_REQ)
    def test_herkansing_neemt_de_eigen_bestaande_boeking_over(self, req: MagicMock) -> None:
        req.side_effect = [
            rows_as_results([{"EntryID": SALES_ENTRY, "Customer": GUID_A}]),
            rows_as_results(_found_lines()),
            rows_as_results([{"EntryID": GUID_B, "JournalCode": "10"}]),
        ]

        self.assertEqual(push_receipt(self.config, PAYMENT), GUID_B)
        self.assertEqual(req.call_count, 3, "geen tweede boeking")

    @patch(_REQ)
    def test_kenmerk_in_twee_boekingen_boekt_niets(self, req: MagicMock) -> None:
        req.side_effect = [
            rows_as_results([{"EntryID": SALES_ENTRY, "Customer": GUID_A}]),
            rows_as_results([*_found_lines(GUID_A), *_found_lines(GUID_B)]),
        ]

        with self.assertRaisesMessage(AccountingSyncError, "2 kasboekingen"):
            push_receipt(self.config, PAYMENT)
        self.assertEqual(req.call_count, 2)

    @patch(_REQ)
    def test_verkoopboeking_weg_boekt_niets(self, req: MagicMock) -> None:
        req.side_effect = [rows_as_results([])]

        with self.assertRaisesMessage(AccountingSyncError, "verkoopboeking"):
            push_receipt(self.config, PAYMENT)
        self.assertEqual(req.call_count, 1)

    def test_geen_of_twee_debiteurenrekeningen_is_een_fout(self) -> None:
        creds = self.config.credentials
        accounts = creds[exact_setup.ACCOUNTS_KEY]
        for extra in ([], [{"id": GUID_B, "code": "1310", "name": "Debiteuren 2", "type": 20}]):
            with self.subTest(extra=extra):
                rows = [a for a in accounts if a["type"] != 20] if not extra else accounts + extra
                creds[exact_setup.ACCOUNTS_KEY] = rows
                self.config.credentials = creds
                with self.assertRaisesMessage(AccountingSyncError, "Debiteuren"):
                    push_receipt(self.config, PAYMENT)


class ReceiptNumberRangeTests(MadeFlowTestCase):
    def test_dagomzet_krijgt_nooit_een_nummer_uit_de_ontvangstreeks(self) -> None:
        config = SimpleNamespace(tenant_id=1, tenant=SimpleNamespace(), credentials={})
        entry = SimpleNamespace(tenant_id=1, source=RECEIPT_NUMBER_BASE)
        with self.assertRaises(AccountingSyncError):
            exact_daily_revenue._checked_number(config, entry)

    def test_eindtoets_telt_alleen_regels_met_het_kenmerk_van_een_dagomzet(self) -> None:
        """In het kasboek boeken ook de boekhouder, de kastelling en de ontvangsten."""
        rows = [
            {"EntryID": "a", "GLAccount": "g", "AmountFC": -10, "AmountVATFC": None,
             "VATCode": "", "Status": 50, "Description": "Dagomzet MadeFlow 2027-03-14 [MF 12]"},
            {"EntryID": "a", "GLAccount": "kas", "AmountFC": 10, "AmountVATFC": None,
             "VATCode": "", "Status": 50, "Description": "Dagomzet MadeFlow 2027-03-14 [MF 12]"},
            {"EntryID": "b", "GLAccount": "g", "AmountFC": 109, "AmountVATFC": None,
             "VATCode": "", "Status": 20, "Description": f"Ontvangst x [MFO {RECEIPT_NUMBER_BASE + 1}]"},
            {"EntryID": "c", "GLAccount": "g", "AmountFC": 5, "AmountVATFC": None,
             "VATCode": "", "Status": 20, "Description": "Kastelling [MFK 3]"},
            {"EntryID": "d", "GLAccount": "g", "AmountFC": 20, "AmountVATFC": None,
             "VATCode": "", "Status": 20, "Description": "Glazenwasser"},
        ]  # fmt: skip
        amounts, _vat, open_entries = exact_month_check._in_exact(rows, "kas")
        self.assertEqual(amounts, {"g|": Decimal("10")})
        self.assertEqual(open_entries, 0)

    def test_maandcheck_telt_cadeaubon_met_code_0_mee(self) -> None:
        """Vorm uit de proef in Proefadministratie (7 dec 2026): code 0 zonder btw-bedrag en zonder btw-regel."""
        mark = "Dagomzet MadeFlow 2027-03-14 [MF 12]"
        rows = [
            {"EntryID": "a", "GLAccount": "omzet", "AmountFC": -10, "AmountVATFC": -0.9,
             "VATCode": "3  ", "Status": 20, "Description": mark},
            {"EntryID": "a", "GLAccount": "btw", "AmountFC": -0.9, "AmountVATFC": None,
             "VATCode": "3  ", "Status": 20, "Description": mark},
            {"EntryID": "a", "GLAccount": "bon", "AmountFC": -25, "AmountVATFC": None,
             "VATCode": "0  ", "Status": 20, "Description": mark},
            {"EntryID": "a", "GLAccount": "pin", "AmountFC": 25, "AmountVATFC": None,
             "VATCode": None, "Status": 20, "Description": mark},
        ]  # fmt: skip
        amounts, vat, _open = exact_month_check._in_exact(rows, "kas")
        self.assertEqual(
            amounts,
            {"omzet|3": Decimal("10.9"), "bon|0": Decimal("25"), "pin|": Decimal("-25")},
        )
        self.assertEqual(vat, {"3": Decimal("-0.9")})
