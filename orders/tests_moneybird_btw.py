"""Tests voor de Moneybird btw-tarief lookup en sales-only mapping-build.

Deze tests gebruiken bewust het ECHTE export-formaat van een tarief: een
breuk-string ("0.0900"), niet het percentage ("9.0"). De bestaande
`tests_moneybird_sync`-fixture gebruikt "9.0" en maskeerde daardoor de bug die
alle 29 KRS-facturen op 21% zette (zie tripwire 2026-06-01 in het plan).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.accounting_tax_setup import build_sales_tax_rate_map
from orders.services.providers.moneybird import (
    _build_detail_lines,
    _build_vat_detail,
    _map_tax_rate_id,
    push_invoice,
)
from orders.tests_provider_fixtures import make_recipient_snapshot


class MoneybirdBtwTestBase(MadeFlowTestCase):
    """Config met een sales-only mapping op percentage-sleutels."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "test-token",
                "refresh_token": "test-refresh",
                "expires_at": 9999999999,
                "administration_id": "123456",
                "tax_rates": {"9.0": "sales-9", "21.0": "sales-21", "0.0": "sales-0"},
            },
        )

    def _export_with_rate(
        self, tax_rate: str, base: str = "6.00", amount: str = "0.54", rate_display: str = "9%"
    ) -> dict[str, Any]:
        """Bouw een export_dict met één vat_breakdown-regel op het gegeven tarief."""
        return {
            "invoice_number": "MF-2026-0001",
            "invoice_date": "2026-03-31",
            "due_date": "2026-04-14",
            "currency": "EUR",
            "recipient": dict(
                make_recipient_snapshot(person="Test Klant", email="test@example.com")
            ),
            "vat_breakdown": [
                {"rate": tax_rate, "rate_display": rate_display, "base": base, "amount": amount},
            ],
        }


class MapTaxRateIdTests(MoneybirdBtwTestBase):
    """De genormaliseerde lookup matcht breuk-formaat op percentage-sleutels."""

    def test_fraction_9pct_resolves_to_sales_id(self) -> None:
        self.assertEqual(_map_tax_rate_id(self.config, "0.0900"), "sales-9")

    def test_fraction_21pct_resolves_to_sales_id(self) -> None:
        self.assertEqual(_map_tax_rate_id(self.config, "0.2100"), "sales-21")

    def test_fraction_0pct_resolves_to_zero_id(self) -> None:
        self.assertEqual(_map_tax_rate_id(self.config, "0.0000"), "sales-0")

    def test_unknown_rate_returns_none(self) -> None:
        # 6% zit niet in de mapping -> None (caller beslist fail-closed).
        self.assertIsNone(_map_tax_rate_id(self.config, "0.0600"))

    def test_pct_and_fraction_resolve_to_same_id(self) -> None:
        """Regressie-guard: percentage- en breuk-input matchen hetzelfde id."""
        self.assertEqual(
            _map_tax_rate_id(self.config, "9.0"),
            _map_tax_rate_id(self.config, "0.0900"),
        )


class BuildVatDetailFailClosedTests(MoneybirdBtwTestBase):
    """Fail-closed gebeurt vóór elke API-call (geen factuur bij onbekend tarief).

    Eén regel per btw-tarief uit de vat_breakdown; het tarief-id wordt per
    tarief gemapt. De fail-closed-logica is identiek aan voorheen.
    """

    def test_unknown_nonzero_rate_raises(self) -> None:
        vat = {"rate": "0.0600", "rate_display": "6%", "base": "10.00", "amount": "0.60"}
        with self.assertRaises(AccountingSyncError):
            _build_vat_detail(self.config, vat)

    def test_known_rate_sets_sales_tax_rate_id(self) -> None:
        vat = {"rate": "0.0900", "rate_display": "9%", "base": "6.00", "amount": "0.54"}
        detail = _build_vat_detail(self.config, vat)
        self.assertEqual(detail["tax_rate_id"], "sales-9")

    def test_zero_rate_passes_without_id(self) -> None:
        """0% mag door, ook zonder 0%-mapping (Moneybird 0% is veilig)."""
        cfg = self.config
        cfg.credentials["tax_rates"] = {"9.0": "sales-9"}  # geen 0%-sleutel
        vat = {"rate": "0.0000", "rate_display": "0%", "base": "30.00", "amount": "0.00"}
        detail = _build_vat_detail(cfg, vat)
        self.assertNotIn("tax_rate_id", detail)


class VatDetailInclTests(MoneybirdBtwTestBase):
    """Per-tarief incl-bedrag sturen (grondslag + centraal btw-bedrag).

    Moneybird krijgt het incl-bedrag (base + amount) met prices_are_incl_tax=true
    en haalt de btw er zelf uit -> exact ons centrale per-tarief-bedrag. B2C-case:
    een EUR 2,00-brood (basis 1,83 + btw 0,17) -> price 2,00, niet 1,99.
    """

    def test_price_is_base_plus_amount_b2c(self) -> None:
        vat = {"rate": "0.0900", "rate_display": "9%", "base": "1.83", "amount": "0.17"}
        detail = _build_vat_detail(self.config, vat)
        self.assertEqual(detail["amount"], "1")
        self.assertEqual(detail["price"], "2.00")  # niet 1.99 (incl-stand)
        self.assertEqual(detail["tax_rate_id"], "sales-9")

    def test_price_is_base_plus_amount_b2b(self) -> None:
        vat = {"rate": "0.0900", "rate_display": "9%", "base": "412.39", "amount": "37.12"}
        detail = _build_vat_detail(self.config, vat)
        self.assertEqual(detail["price"], "449.51")
        self.assertEqual(detail["description"], "Omzet 9%")


class PushInvoiceTaxTests(MoneybirdBtwTestBase):
    """Integratie: het juiste sales-id belandt in de payload naar Moneybird."""

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_fraction_rate_lands_as_sales_id_in_payload(self, mock_req: MagicMock) -> None:
        contact_resp = MagicMock(status_code=200, json=lambda: [])
        create_contact_resp = MagicMock(status_code=201, json=lambda: {"id": "contact-1"})
        invoice_resp = MagicMock(status_code=201, json=lambda: {"id": "inv-123"})
        mock_req.side_effect = [contact_resp, create_contact_resp, invoice_resp]

        push_invoice(self.config, self._export_with_rate("0.0900"))

        invoice_call = mock_req.call_args_list[2]
        payload = invoice_call.kwargs.get("json_data") or invoice_call[0][3]
        self.assertTrue(payload["sales_invoice"]["prices_are_incl_tax"])
        detail = payload["sales_invoice"]["details_attributes"][0]
        self.assertEqual(detail["tax_rate_id"], "sales-9")
        # Eén regel per tarief, incl-bedrag (base 6,00 + btw 0,54 = 6,54).
        self.assertEqual(detail["amount"], "1")
        self.assertEqual(detail["price"], "6.54")

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_unknown_rate_blocks_invoice_creation(self, mock_req: MagicMock) -> None:
        """Onbekend non-zero tarief -> geen sales_invoices POST."""
        contact_resp = MagicMock(status_code=200, json=lambda: [])
        create_contact_resp = MagicMock(status_code=201, json=lambda: {"id": "contact-1"})
        mock_req.side_effect = [contact_resp, create_contact_resp]

        with self.assertRaises(AccountingSyncError):
            push_invoice(self.config, self._export_with_rate("0.0600"))

        called_urls = [call.args[1] for call in mock_req.call_args_list]
        self.assertFalse(any("sales_invoices.json" in url for url in called_urls))


class VatBreakdownPerRateTests(MoneybirdBtwTestBase):
    """Eén detail per btw-tarief uit de vat_breakdown (geen per-product-regels).

    De vat_breakdown bevat geen order_header-regels meer, dus de oude
    header-skip is niet meer nodig. Gemengde tarieven = een regel per tarief.
    """

    def _mixed_export(self) -> dict[str, Any]:
        export = self._export_with_rate("0.0900")
        export["vat_breakdown"] = [
            {"rate": "0.0900", "rate_display": "9%", "base": "100.00", "amount": "9.00"},
            {"rate": "0.2100", "rate_display": "21%", "base": "50.00", "amount": "10.50"},
        ]
        return export

    def test_one_detail_per_rate(self) -> None:
        details = _build_detail_lines(self.config, self._mixed_export())
        self.assertEqual(len(details), 2)
        self.assertEqual([d["price"] for d in details], ["109.00", "60.50"])
        self.assertEqual([d["tax_rate_id"] for d in details], ["sales-9", "sales-21"])

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_mixed_rate_invoice_syncs(self, mock_req: MagicMock) -> None:
        contact_resp = MagicMock(status_code=200, json=lambda: [])
        create_contact_resp = MagicMock(status_code=201, json=lambda: {"id": "contact-1"})
        invoice_resp = MagicMock(status_code=201, json=lambda: {"id": "inv-123"})
        mock_req.side_effect = [contact_resp, create_contact_resp, invoice_resp]

        ext_id = push_invoice(self.config, self._mixed_export())

        self.assertEqual(ext_id, "inv-123")
        invoice_call = mock_req.call_args_list[2]
        payload = invoice_call.kwargs.get("json_data") or invoice_call[0][3]
        details = payload["sales_invoice"]["details_attributes"]
        self.assertEqual(len(details), 2)
        self.assertEqual({d["tax_rate_id"] for d in details}, {"sales-9", "sales-21"})


class MoneybirdReadbackTests(MoneybirdBtwTestBase):
    """Gesimuleerde readback: het Moneybird-factuurtotaal == invoice.total_incl_vat.

    Moneybird haalt met prices_are_incl_tax=true de btw uit het verstuurde
    incl-bedrag. We simuleren die extractie en asserteren dat het teruggelezen
    total_price_incl_tax exact ons factuurtotaal is. LET OP: dit is een mock; de
    ECHTE acceptatie is een live canary-factuur naar Moneybird (handmatig, vóór
    deploy) - status=synced telt niet als bewijs.
    """

    def _moneybird_readback_total(self, payload: dict[str, Any]) -> Decimal:
        """Simuleer hoe Moneybird het factuurtotaal uit de incl-regels berekent."""
        return sum(
            (Decimal(d["price"]) for d in payload["sales_invoice"]["details_attributes"]),
            Decimal("0.00"),
        )

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_readback_equals_invoice_total_b2c(self, mock_req: MagicMock) -> None:
        contact_resp = MagicMock(status_code=200, json=lambda: [])
        create_contact_resp = MagicMock(status_code=201, json=lambda: {"id": "contact-1"})
        invoice_resp = MagicMock(status_code=201, json=lambda: {"id": "inv-1"})
        mock_req.side_effect = [contact_resp, create_contact_resp, invoice_resp]

        # B2C EUR 2,00: basis 1,83 + btw 0,17. total_incl_vat = 2,00.
        export = self._export_with_rate("0.0900", base="1.83", amount="0.17")
        export["total_incl_vat"] = "2.00"
        push_invoice(self.config, export)

        payload = (
            mock_req.call_args_list[2].kwargs.get("json_data") or mock_req.call_args_list[2][0][3]
        )
        self.assertEqual(self._moneybird_readback_total(payload), Decimal("2.00"))


class BuildSalesTaxRateMapTests(MadeFlowTestCase):
    """De mapping-build neemt uitsluitend sales_invoice-tarieven mee."""

    def test_only_sales_ids_included(self) -> None:
        tax_rates_json = [
            {"id": "1001", "percentage": "9.0", "tax_rate_type": "sales_invoice"},
            {"id": "2001", "percentage": "9.0", "tax_rate_type": "purchase_invoice"},
            {"id": "1002", "percentage": "21.0", "tax_rate_type": "sales_invoice"},
            {"id": "2002", "percentage": "21.0", "tax_rate_type": "purchase_invoice"},
        ]
        result = build_sales_tax_rate_map(tax_rates_json)
        self.assertEqual(result, {"9.0": "1001", "21.0": "1002"})
