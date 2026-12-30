"""Tests: Moneybird-factuurregels met omzetrekening (COMMIT_4b).

Met ``ledger_accounts_mapping`` stuurt de factuur- en creditnota-push per btw-tarief x
omzetrekening één regel met ``ledger_account_id``. Zonder mapping blijft het oude
gedrag (zie ``tests_moneybird_btw``). Per tarief (``omzet_9``/``omzet_21``) wint van de
categorie (besluit 27 sep 2026).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from core.exceptions import AccountingSyncError
from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig
from orders.services.providers.moneybird import push_credit_note, push_invoice
from orders.tests_provider_fixtures import make_recipient_snapshot


def _item(ledger: str | None, rate: str, total: str) -> dict[str, Any]:
    item: dict[str, Any] = {"product_name": "x", "tax_rate": rate, "line_total": total}
    if ledger is not None:
        item["ledger_category"] = ledger
    return item


class MoneybirdLedgerLinesTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "t",
                "refresh_token": "r",
                "expires_at": 9999999999,
                "administration_id": "123",
                "tax_rates": {"9.0": "tax-9", "21.0": "tax-21", "0.0": "tax-0"},
                "ledger_accounts_mapping": {
                    "8001": "acc-laag",
                    "0000": "acc-laag",
                    "8002": "acc-hoog",
                    "8010": "acc-laag",
                },
            },
        )

    def _export(self, items: list[dict[str, Any]], vat: list[dict[str, str]]) -> dict[str, Any]:
        return {
            "invoice_number": "KRS-2026-0200",
            "invoice_date": "2026-10-01",
            "due_date": "2026-10-15",
            "currency": "EUR",
            "recipient": dict(make_recipient_snapshot(person="Lotus", email="lotus@example.com")),
            "line_items": [{"type": "order_header", "order_number": "1"}, *items],
            "vat_breakdown": vat,
        }

    def _lotus(self) -> dict[str, Any]:
        """Het mockup-voorbeeld: brood 100 + taart 20 (9%), servetten 10 + verzending 5 (21%)."""
        return self._export(
            [
                _item("8001", "0.0900", "100.00"),
                _item("8002", "0.0900", "20.00"),
                _item("8002", "0.2100", "10.00"),
                _item("8010", "0.2100", "5.00"),
            ],
            [
                {"rate": "0.0900", "base": "120.00", "amount": "10.80"},
                {"rate": "0.2100", "base": "15.00", "amount": "3.15"},
            ],
        )

    def _push(
        self, mock_req: MagicMock, export: dict[str, Any], credit: bool = False
    ) -> list[dict[str, Any]]:
        mock_req.side_effect = [
            MagicMock(
                status_code=200,
                json=lambda: [
                    {
                        "id": "c1",
                        "email": "lotus@example.com",
                        "send_invoices_to_email": "lotus@example.com",
                    }
                ],
            ),
            MagicMock(status_code=201, json=lambda: {"id": "inv-1"}),
        ]
        if credit:
            push_credit_note(self.config, export, "orig-1")
        else:
            push_invoice(self.config, export)
        payload = (
            mock_req.call_args_list[-1].kwargs.get("json_data") or mock_req.call_args_list[-1][0][3]
        )
        details: list[dict[str, Any]] = payload["sales_invoice"]["details_attributes"]
        return details

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_category_mode_one_line_per_account_and_rate(self, mock_req: MagicMock) -> None:
        details = self._push(mock_req, self._lotus())
        got = {(d["ledger_account_id"], d["tax_rate_id"]): Decimal(d["price"]) for d in details}
        # 9%: 8001 -> laag, 8002 -> hoog; 21%: 8002 -> hoog, 8010 -> laag.
        self.assertEqual(
            set(got),
            {
                ("acc-laag", "tax-9"),
                ("acc-hoog", "tax-9"),
                ("acc-hoog", "tax-21"),
                ("acc-laag", "tax-21"),
            },
        )
        self.assertEqual(sum(got.values()), Decimal("148.95"))

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_rate_mode_two_lines_on_the_right_accounts(self, mock_req: MagicMock) -> None:
        self.config.credentials["ledger_accounts_mapping"].update(
            {"omzet_9": "acc-laag", "omzet_21": "acc-hoog"}
        )
        details = self._push(mock_req, self._lotus())
        got = [(d["ledger_account_id"], d["tax_rate_id"], d["price"]) for d in details]
        self.assertEqual(got, [("acc-laag", "tax-9", "130.80"), ("acc-hoog", "tax-21", "18.15")])

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_readback_equals_total_incl(self, mock_req: MagicMock) -> None:
        details = self._push(mock_req, self._lotus())
        self.assertEqual(
            sum((Decimal(d["price"]) for d in details), Decimal("0.00")), Decimal("148.95")
        )

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_missing_code_fails_closed_before_any_call(self, mock_req: MagicMock) -> None:
        export = self._export(
            [_item("8099", "0.0900", "10.00")],
            [{"rate": "0.0900", "base": "10.00", "amount": "0.90"}],
        )
        with self.assertRaises(AccountingSyncError):
            push_invoice(self.config, export)
        self.assertEqual(mock_req.call_count, 0)

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_old_snapshot_without_code_falls_back_to_0000(self, mock_req: MagicMock) -> None:
        export = self._export(
            [_item(None, "0.0900", "10.00")],
            [{"rate": "0.0900", "base": "10.00", "amount": "0.90"}],
        )
        details = self._push(mock_req, export)
        self.assertEqual(
            [(d["ledger_account_id"], d["price"]) for d in details], [("acc-laag", "10.90")]
        )

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_credit_note_negative_lines_close(self, mock_req: MagicMock) -> None:
        export = self._export(
            [_item("8001", "0.0900", "-100.00"), _item("8002", "0.0900", "-20.00")],
            [{"rate": "0.0900", "base": "-120.00", "amount": "-10.80"}],
        )
        details = self._push(mock_req, export, credit=True)
        self.assertEqual(
            sum((Decimal(d["price"]) for d in details), Decimal("0.00")), Decimal("-130.80")
        )
        self.assertTrue(all(Decimal(d["price"]) < 0 for d in details))

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_mapping_comes_from_own_config_only(self, mock_req: MagicMock) -> None:
        """Tenant-isolatie: een andere tenant met een andere mapping beïnvloedt niets."""
        AccountingConfig.objects.create(
            tenant=self.other_tenant,
            provider="moneybird",
            credentials={"ledger_accounts_mapping": {"8001": "acc-vreemd"}},
        )
        details = self._push(mock_req, self._lotus())
        self.assertNotIn("acc-vreemd", {d["ledger_account_id"] for d in details})
