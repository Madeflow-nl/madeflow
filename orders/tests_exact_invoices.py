"""Facturen en creditnota's naar Exact: klant, regels per tarief, eigen nummer, nooit dubbel."""

from __future__ import annotations

import copy
from typing import Any
from unittest.mock import MagicMock, patch
from urllib.parse import unquote

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.providers import exact_client as client
from orders.services.providers import exact_setup
from orders.services.providers.exact_invoices import (
    build_sales_entry,
    entry_number_for,
    find_or_create_account,
    push_credit_note,
    push_invoice,
)
from orders.tests_exact_fixtures import (
    DIVISION,
    GL,
    GUID_A,
    GUID_B,
    JOURNALS,
    FakeResponse,
    attach_token_chain,
    created,
    rows_as_list,
    rows_as_results,
    validation_error,
    with_setup,
)
from orders.tests_provider_fixtures import make_recipient_snapshot

_REQ = "orders.services.providers.exact_client.requests.request"

EXPORT: dict[str, Any] = {
    "invoice_number": "MF-2027-0412",
    "invoice_date": "2027-03-14",
    "due_date": "2027-03-28",
    "is_credit_note": False,
    "credit_for_number": None,
    "recipient": dict(make_recipient_snapshot(person="Test Klant", email="klant@voorbeeld.test")),
    "vat_breakdown": [
        {"rate": "0.0900", "base": "100.00", "amount": "9.00"},
        {"rate": "0.2100", "base": "3.05", "amount": "0.64"},
    ],
}


def _entry_created(entry_id: str = GUID_B) -> FakeResponse:
    return FakeResponse(201, {"d": {"EntryID": entry_id, "EntryNumber": 27000412}})


class InvoiceBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION},
        )
        attach_token_chain(self.config)
        with_setup(self.config)

    def _export(self, **changes: Any) -> dict[str, Any]:
        return copy.deepcopy(EXPORT) | changes


class EntryNumberTests(MadeFlowTestCase):
    def test_jaar_en_volgnummer_worden_acht_cijfers(self) -> None:
        self.assertEqual(entry_number_for("MF-2027-0412"), 27000412)
        self.assertEqual(entry_number_for("KRS-2026-0001"), 26000001)
        self.assertEqual(entry_number_for(" AB-2027-123456 "), 27123456)

    def test_creditnota_heeft_een_eigen_reeks_en_botst_niet_met_een_factuur(self) -> None:
        # MadeFlow telt creditnota's apart: CN-2027-0001 bestaat naast MF-2027-0001.
        self.assertEqual(entry_number_for("CN-2027-0001", credit=True), 27500001)
        self.assertNotEqual(
            entry_number_for("CN-2027-0001", credit=True), entry_number_for("MF-2027-0001")
        )

    def test_onherkenbaar_of_te_groot_nummer_faalt(self) -> None:
        for nummer in ("", "FACTUUR-12", "MF-2027-500000"):
            with self.subTest(nummer=nummer), self.assertRaises(AccountingSyncError):
                entry_number_for(nummer)


class BuildSalesEntryTests(InvoiceBase):
    def test_regels_per_tarief_inclusief_met_eigen_btw(self) -> None:
        """Proef 30 nov 2026 (vorm C): bedrag inclusief, inclusief-code en ons btw-bedrag."""
        entry = build_sales_entry(self.config, self._export(), GUID_A)
        regels = {ln["VATCode"]: ln for ln in entry["SalesEntryLines"]}
        self.assertEqual(regels["3"]["GLAccount"], GL["8010"])
        self.assertEqual((regels["3"]["AmountFC"], regels["3"]["VATAmountFC"]), ("109.00", "9.00"))
        self.assertEqual(regels["4"]["GLAccount"], GL["8000"])
        self.assertEqual((regels["4"]["AmountFC"], regels["4"]["VATAmountFC"]), ("3.69", "0.64"))

    def test_kop_met_dagboek_nummer_referentie_en_data(self) -> None:
        entry = build_sales_entry(self.config, self._export(), GUID_A)
        self.assertEqual((entry["Journal"], entry["Type"]), ("70", 20))
        self.assertEqual((entry["EntryNumber"], entry["YourRef"]), (27000412, "MF-2027-0412"))
        self.assertEqual(entry["EntryDate"], "2027-03-14T00:00:00")
        self.assertEqual(entry["DueDate"], "2027-03-28T00:00:00")
        self.assertEqual(entry["Customer"], GUID_A)

    def test_creditnota_is_type_21_met_het_origineel_in_de_omschrijving(self) -> None:
        export = self._export(
            invoice_number="CN-2027-0007",
            is_credit_note=True,
            credit_for_number="MF-2027-0412",
            vat_breakdown=[{"rate": "0.0900", "base": "-100.00", "amount": "-9.00"}],
        )
        entry = build_sales_entry(self.config, export, GUID_A)
        self.assertEqual(entry["Type"], 21)
        self.assertEqual(
            entry["Description"], "Creditfactuur CN-2027-0007 bij factuur MF-2027-0412"
        )
        self.assertEqual(entry["SalesEntryLines"][0]["AmountFC"], "-109.00")
        self.assertEqual(entry["SalesEntryLines"][0]["VATAmountFC"], "-9.00")

    def test_tarief_zonder_inrichting_faalt_in_de_service(self) -> None:
        export = self._export(vat_breakdown=[{"rate": "0.0000", "base": "10.00", "amount": "0.00"}])
        with self.assertRaises(AccountingSyncError):
            build_sales_entry(self.config, export, GUID_A)

    def test_zonder_verkoopboek_geen_boeking(self) -> None:
        self.config.credentials[exact_setup.SETUP_KEY] = {}
        with self.assertRaises(AccountingSyncError):
            build_sales_entry(self.config, self._export(), GUID_A)


class AccountTests(InvoiceBase):
    @patch(_REQ)
    def test_klant_gevonden_op_email(self, req: MagicMock) -> None:
        req.return_value = rows_as_results([{"ID": GUID_A, "Name": "Test Klant"}])
        self.assertEqual(find_or_create_account(self.config, EXPORT["recipient"]), GUID_A)
        self.assertEqual(req.call_count, 1)
        self.assertIn("Email eq 'klant@voorbeeld.test'", unquote(req.call_args.args[1]))

    @patch(_REQ)
    def test_niet_gevonden_maakt_een_klant_aan(self, req: MagicMock) -> None:
        req.side_effect = [rows_as_results([]), rows_as_list(JOURNALS[:1]), created(GUID_B)]
        self.assertEqual(find_or_create_account(self.config, EXPORT["recipient"]), GUID_B)
        payload = req.call_args.kwargs["json"]
        self.assertEqual(
            (payload["Name"], payload["Email"]), ("Test Klant", "klant@voorbeeld.test")
        )

    @patch(_REQ)
    def test_lege_lijst_zonder_leesrecht_maakt_geen_nieuwe_klant(self, req: MagicMock) -> None:
        # Exact geeft bij ontbrekend leesrecht HTTP 200 met een lege lijst, ook op de proef.
        req.return_value = rows_as_results([])
        with self.assertRaises(client.ExactRejected):
            find_or_create_account(self.config, EXPORT["recipient"])
        self.assertEqual(req.call_count, 2)

    @patch(_REQ)
    def test_mislukte_zoekvraag_maakt_geen_nieuwe_klant(self, req: MagicMock) -> None:
        req.return_value = FakeResponse(403, {"error": {"message": {"value": "Forbidden"}}})
        with self.assertRaises(client.ExactRejected):
            find_or_create_account(self.config, EXPORT["recipient"])
        self.assertEqual(req.call_count, 1)

    @patch(_REQ)
    def test_zonder_email_alleen_bij_precies_een_naamgenoot(self, req: MagicMock) -> None:
        zonder = dict(make_recipient_snapshot(person="Jan de Vries", email=""))
        req.return_value = rows_as_results([{"ID": GUID_A, "Name": "Jan de Vries"}])
        self.assertEqual(find_or_create_account(self.config, zonder), GUID_A)
        req.reset_mock()
        req.side_effect = [
            rows_as_results([{"ID": GUID_A}, {"ID": "nog-een"}]),
            created(GUID_B),
        ]
        self.assertEqual(find_or_create_account(self.config, zonder), GUID_B)

    @patch(_REQ)
    def test_apostrof_en_ampersand_breken_de_zoekvraag_niet(self, req: MagicMock) -> None:
        req.return_value = rows_as_results([{"ID": GUID_A}])
        lastig = dict(make_recipient_snapshot(person="x", email="o'brien&co@voorbeeld.test"))
        find_or_create_account(self.config, lastig)
        url = req.call_args.args[1]
        self.assertEqual(url.count("&"), 1)  # alleen de scheiding tussen $select en $filter
        self.assertIn("Email eq 'o''brien&co@voorbeeld.test'", unquote(url))


class PushInvoiceTests(InvoiceBase):
    @patch(_REQ)
    def test_factuur_wordt_geboekt_op_de_klant(self, req: MagicMock) -> None:
        req.side_effect = [rows_as_results([{"ID": GUID_A}]), _entry_created()]
        self.assertEqual(push_invoice(self.config, self._export()), GUID_B)
        payload = req.call_args.kwargs["json"]
        self.assertEqual((payload["Customer"], payload["Journal"]), (GUID_A, "70"))
        self.assertTrue(all(ln["GLAccount"] and ln["VATCode"] for ln in payload["SalesEntryLines"]))

    @patch(_REQ)
    def test_herkansing_vindt_de_bestaande_boeking_op_nummer(self, req: MagicMock) -> None:
        bestaand = "66666666-aaaa-4bbb-8ccc-000000000001"
        req.side_effect = [
            rows_as_results([{"ID": GUID_A}]),
            validation_error("In gebruik: Boekstuknummer"),
            rows_as_results(
                [
                    {
                        "EntryID": bestaand,
                        "EntryNumber": 27000412,
                        "Journal": "70",
                        "YourRef": "MF-2027-0412",
                    }
                ]
            ),
        ]
        self.assertEqual(push_invoice(self.config, self._export()), bestaand)
        self.assertIn("EntryNumber eq 27000412", req.call_args.args[1])

    @patch(_REQ)
    def test_nummer_bezet_door_een_andere_boeking_telt_niet_als_geboekt(
        self, req: MagicMock
    ) -> None:
        req.side_effect = [
            rows_as_results([{"ID": GUID_A}]),
            validation_error("In gebruik: Boekstuknummer"),
            rows_as_results(
                [{"EntryID": "van-iets-anders", "EntryNumber": 27000412, "YourRef": "MF-2027-0001"}]
            ),
        ]
        with self.assertRaises(client.ExactRejected):
            push_invoice(self.config, self._export())

    @patch(_REQ)
    def test_onvolledige_inrichting_maakt_geen_klant_aan(self, req: MagicMock) -> None:
        export = self._export(vat_breakdown=[{"rate": "0.0000", "base": "5.00", "amount": "0.00"}])
        with self.assertRaises(AccountingSyncError):
            push_invoice(self.config, export)
        req.assert_not_called()

    def test_creditnota_zonder_geboekt_origineel_wordt_niet_geboekt(self) -> None:
        with patch(_REQ) as req, self.assertRaises(AccountingSyncError):
            push_credit_note(self.config, self._export(), "")
        req.assert_not_called()

    @patch(_REQ)
    def test_creditnota_met_origineel_boekt_type_21(self, req: MagicMock) -> None:
        req.side_effect = [rows_as_results([{"ID": GUID_A}]), _entry_created()]
        export = self._export(
            invoice_number="CN-2027-0412",
            credit_for_number="MF-2027-0412",
            vat_breakdown=[{"rate": "0.0900", "base": "-100.00", "amount": "-9.00"}],
        )
        push_credit_note(self.config, export, "origineel-id")
        payload = req.call_args.kwargs["json"]
        self.assertEqual((payload["Type"], payload["EntryNumber"]), (21, 27500412))
