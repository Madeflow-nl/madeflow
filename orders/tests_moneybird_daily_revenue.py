"""Tests: dagomzet als Moneybird externe verkoopfactuur (COMMIT_6, ADR-0014).

HTTP gemockt op ``_request_with_retry``/``_get_headers`` in de nieuwe module; geen live
calls. Payload-vorm volgt de spike van 27 sep 2026.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from core.exceptions import AccountingSyncError
from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig, DailyRevenue
from orders.services.accounting_sync import sync_daily_revenue
from orders.services.providers.moneybird_daily_revenue import (
    ensure_daily_revenue_contact,
    push_daily_revenue_external,
)

MODULE = "orders.services.providers.moneybird_daily_revenue"


def _resp(status: int, body: Any) -> MagicMock:
    return MagicMock(status_code=status, json=lambda: body, text=str(body))


def _credentials(**extra: Any) -> dict[str, Any]:
    return {
        "access_token": "t",
        "refresh_token": "r",
        "expires_at": 9999999999,
        "administration_id": "adm-a",
        "tax_rates": {"9.0": "tax-9", "21.0": "tax-21", "0.0": "tax-0"},
        "ledger_accounts_mapping": {"8001": "acc-laag", "0000": "acc-laag", "8002": "acc-hoog"},
        **extra,
    }


@patch(f"{MODULE}._get_headers", return_value={})
@patch(f"{MODULE}._request_with_retry")
class PushDailyRevenueExternalTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials=_credentials(daily_revenue_contact_id="contact-a"),
        )

    def _export(self, **overrides: Any) -> dict[str, Any]:
        export: dict[str, Any] = {
            "date": "2026-10-01",
            "location": "Winkel",
            "id": 7,
            "is_correction": False,
            "total_incl_vat": "297.43",
            "vat_breakdown": [
                {"rate": "0.0900", "base": "261.30", "amount": "23.52"},
                {"rate": "0.2100", "base": "10.18", "amount": "2.43"},
            ],
            "ledger_vat_breakdown": [
                {"ledger_category": "8001", "rate": "0.0900", "base": "254.88", "amount": "22.94"},
                {"ledger_category": "0000", "rate": "0.0900", "base": "6.42", "amount": "0.58"},
                {"ledger_category": "8002", "rate": "0.2100", "base": "10.18", "amount": "2.43"},
            ],
        }
        export.update(overrides)
        return export

    def _posted_invoice(self, mock_req: MagicMock) -> dict[str, Any]:
        call = next(
            c
            for c in mock_req.call_args_list
            if c[0][0] == "POST" and "external_sales_invoices" in c[0][1]
        )
        payload: dict[str, Any] = call[0][3]["external_sales_invoice"]
        return payload

    def test_payload_one_line_per_rate_and_account(
        self, mock_req: MagicMock, _h: MagicMock
    ) -> None:
        mock_req.side_effect = [_resp(200, []), _resp(201, {"id": "ext-1"})]
        self.assertEqual(push_daily_revenue_external(self.config, self._export()), "ext-1")
        invoice = self._posted_invoice(mock_req)
        self.assertEqual(invoice["reference"], "DO20261001-Winkel")
        self.assertEqual(invoice["date"], "2026-10-01")
        self.assertEqual(invoice["contact_id"], "contact-a")
        self.assertTrue(invoice["prices_are_incl_tax"])
        lines = [
            (d["ledger_account_id"], d["tax_rate_id"], d["price"])
            for d in invoice["details_attributes"]
        ]
        # 8001 en 0000 wijzen naar dezelfde rekening: één 9%-regel.
        self.assertEqual(lines, [("acc-laag", "tax-9", "284.82"), ("acc-hoog", "tax-21", "12.61")])
        self.assertEqual(sum(Decimal(p) for _, _, p in lines), Decimal("297.43"))

    def test_rate_mode_uses_rate_accounts(self, mock_req: MagicMock, _h: MagicMock) -> None:
        self.config.credentials["ledger_accounts_mapping"].update(
            {"omzet_9": "acc-9", "omzet_21": "acc-21"}
        )
        mock_req.side_effect = [_resp(200, []), _resp(201, {"id": "ext-2"})]
        push_daily_revenue_external(self.config, self._export())
        accounts = [
            d["ledger_account_id"] for d in self._posted_invoice(mock_req)["details_attributes"]
        ]
        self.assertEqual(accounts, ["acc-9", "acc-21"])

    def test_existing_reference_is_adopted_without_post(
        self, mock_req: MagicMock, _h: MagicMock
    ) -> None:
        mock_req.side_effect = [
            _resp(
                200,
                [
                    {"id": "other", "reference": "DO20261001-Winkel-C3"},
                    {"id": "ext-9", "reference": "DO20261001-Winkel"},
                ],
            )
        ]
        self.assertEqual(push_daily_revenue_external(self.config, self._export()), "ext-9")
        self.assertEqual(mock_req.call_count, 1)

    def test_lookup_failure_fails_closed(self, mock_req: MagicMock, _h: MagicMock) -> None:
        mock_req.side_effect = [_resp(500, "boom")]
        with self.assertRaises(AccountingSyncError):
            push_daily_revenue_external(self.config, self._export())
        self.assertEqual(mock_req.call_count, 1)

    def test_missing_mapping_code_fails_before_any_call(
        self, mock_req: MagicMock, _h: MagicMock
    ) -> None:
        export = self._export(
            ledger_vat_breakdown=[
                {"ledger_category": "8099", "rate": "0.0900", "base": "261.30", "amount": "23.52"}
            ],
            vat_breakdown=[{"rate": "0.0900", "base": "261.30", "amount": "23.52"}],
        )
        with self.assertRaises(AccountingSyncError):
            push_daily_revenue_external(self.config, export)
        mock_req.assert_not_called()

    def test_unmapped_tax_rate_fails_closed(self, mock_req: MagicMock, _h: MagicMock) -> None:
        self.config.credentials["tax_rates"] = {"9.0": "tax-9"}
        with self.assertRaises(AccountingSyncError):
            push_daily_revenue_external(self.config, self._export())
        mock_req.assert_not_called()

    def test_empty_breakdown_with_revenue_fails_closed(
        self, mock_req: MagicMock, _h: MagicMock
    ) -> None:
        with self.assertRaises(AccountingSyncError):
            push_daily_revenue_external(self.config, self._export(ledger_vat_breakdown=[]))
        mock_req.assert_not_called()

    def test_negative_correction_is_its_own_invoice(
        self, mock_req: MagicMock, _h: MagicMock
    ) -> None:
        """Annulering van EUR 10,90 op 9%: negatieve factuur met referentie -C<pk>."""
        export = self._export(
            id=42,
            is_correction=True,
            date="2026-10-03",
            total_incl_vat="-10.90",
            vat_breakdown=[{"rate": "0.0900", "base": "-10.00", "amount": "-0.90"}],
            ledger_vat_breakdown=[
                {"ledger_category": "8001", "rate": "0.0900", "base": "-10.00", "amount": "-0.90"}
            ],
        )
        mock_req.side_effect = [
            _resp(200, [{"id": "ext-1", "reference": "DO20261003-Winkel"}]),
            _resp(201, {"id": "ext-c"}),
        ]
        self.assertEqual(push_daily_revenue_external(self.config, export), "ext-c")
        invoice = self._posted_invoice(mock_req)
        self.assertEqual(invoice["reference"], "DO20261003-Winkel-C42")
        self.assertEqual(invoice["date"], "2026-10-03")
        self.assertEqual([d["price"] for d in invoice["details_attributes"]], ["-10.90"])

    def test_correction_lookup_never_adopts_the_original(
        self, mock_req: MagicMock, _h: MagicMock
    ) -> None:
        export = self._export(id=42, is_correction=True)
        mock_req.side_effect = [
            _resp(200, [{"id": "ext-orig", "reference": "DO20261001-Winkel"}]),
            _resp(201, {"id": "ext-c2"}),
        ]
        self.assertEqual(push_daily_revenue_external(self.config, export), "ext-c2")

    def test_contact_found_by_exact_name_is_stored(
        self, mock_req: MagicMock, _h: MagicMock
    ) -> None:
        self.config.credentials.pop("daily_revenue_contact_id")
        mock_req.side_effect = [
            _resp(
                200,
                [
                    {"id": "x", "company_name": "Dagomzet oud"},
                    {"id": "c-found", "company_name": "Dagomzet"},
                ],
            )
        ]
        self.assertEqual(ensure_daily_revenue_contact(self.config), "c-found")
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials["daily_revenue_contact_id"], "c-found")

    def test_contact_created_without_email(self, mock_req: MagicMock, _h: MagicMock) -> None:
        self.config.credentials.pop("daily_revenue_contact_id")
        mock_req.side_effect = [_resp(200, []), _resp(201, {"id": "c-new"})]
        self.assertEqual(ensure_daily_revenue_contact(self.config), "c-new")
        self.assertEqual(
            mock_req.call_args_list[1][0][3], {"contact": {"company_name": "Dagomzet"}}
        )

    def test_contact_create_failure_blocks_invoice(
        self, mock_req: MagicMock, _h: MagicMock
    ) -> None:
        self.config.credentials.pop("daily_revenue_contact_id")
        mock_req.side_effect = [_resp(200, []), _resp(200, []), _resp(422, "nope")]
        with self.assertRaises(AccountingSyncError):
            push_daily_revenue_external(self.config, self._export())
        self.assertFalse(
            any(
                "external_sales_invoices.json" == c[0][1].rsplit("/", 1)[-1] and c[0][0] == "POST"
                for c in mock_req.call_args_list
            )
        )

    def test_other_tenant_contact_never_used(self, mock_req: MagicMock, _h: MagicMock) -> None:
        other = AccountingConfig.objects.create(
            tenant=self.other_tenant,
            provider="moneybird",
            is_active=True,
            credentials=_credentials(
                administration_id="adm-b", daily_revenue_contact_id="contact-b"
            ),
        )
        mock_req.side_effect = [_resp(200, []), _resp(201, {"id": "ext-b"})]
        push_daily_revenue_external(other, self._export())
        self.assertEqual(self._posted_invoice(mock_req)["contact_id"], "contact-b")
        self.assertTrue(all("adm-b" in c[0][1] for c in mock_req.call_args_list))


@patch(f"{MODULE}._get_headers", return_value={})
@patch(f"{MODULE}._request_with_retry")
class SyncDailyRevenueExternalIntegrationTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials=_credentials(daily_revenue_contact_id="contact-a"),
        )

    def test_october_day_is_synced_as_external_invoice(
        self, mock_req: MagicMock, _h: MagicMock
    ) -> None:
        dr = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 10, 1),
            order_count=1,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            vat_breakdown=[{"rate": "0.0900", "base": "100.00", "amount": "9.00"}],
            ledger_vat_breakdown=[
                {"ledger_category": "8001", "rate": "0.0900", "base": "100.00", "amount": "9.00"}
            ],
            payment_breakdown=[{"method": "mollie", "amount": "109.00"}],
        )
        mock_req.side_effect = [_resp(200, []), _resp(201, {"id": "ext-10"})]
        sync_daily_revenue(dr)
        dr.refresh_from_db()
        self.assertEqual(
            (dr.accounting_sync_status, dr.accounting_document_type, dr.accounting_external_id),
            ("synced", "external_invoice", "ext-10"),
        )
        self.assertEqual(dr.accounting_sent_vat, {"0.09": "9.00"})  # momentopname bij versturen
        self.assertNotEqual(dr.accounting_payment_status, "skipped")  # zelfde write als "geboekt"
