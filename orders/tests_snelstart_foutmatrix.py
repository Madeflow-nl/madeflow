"""Foutmatrix SnelStart: wat de koppeling doet bij 401, 429, 500, time-out en een dubbele run.

PLAN_BOEKHOUD_SPIEGEL COMMIT_9. Op opgenomen antwoorden, nooit live: elke echte fout telt bij
SnelStart mee in het foutpercentage. Belofte voor de certificering: bij een storing hooguit één
extra aanroep (een vers token na een 401), nooit herhalen in een lus en nooit dubbel boeken.
"""

from __future__ import annotations

import time
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

import requests
from django.core.cache import cache
from django.utils import timezone

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, Invoice, InvoiceReceipt
from orders.services import accounting_payment_sync as aps
from orders.services.providers import snelstart_calls
from orders.services.providers import snelstart_payments as sp
from orders.services.providers import snelstart_setup as ss
from orders.services.providers.snelstart import _find_relation_by_email

_HTTP = "orders.services.providers.snelstart.requests.request"
MEMO = "f5705b59-0000-4000-8000-000000000002"
ONLINE = "8313a057-0000-4000-8000-000000000005"
VERKOOP = "558b9f23-0000-4000-8000-000000000009"


def _resp(status: int, body: Any = None, text: str = "") -> MagicMock:
    return MagicMock(status_code=status, json=lambda: body, text=text or str(body), headers={})


class FoutmatrixBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={
                "primary_key": "pk",
                "client_key": "ck",
                "bearer_token": "bt",
                "bearer_token_expires_at": int(time.time()) + 100_000,
                "selected_admin_id": "adm-1",
                ss.SETUP_KEY: {"receipts_journal": MEMO, "payment_accounts": {"mollie": ONLINE}},
            },
        )

    def _errors_today(self) -> int:
        return snelstart_calls.day_counts(self.tenant.pk, timezone.localdate())["errors"]


class AuthTests(FoutmatrixBase):
    def test_401_geeft_een_keer_een_vers_token(self) -> None:
        token = _resp(200, {"access_token": "nieuw", "expires_in": 3600})
        with patch(_HTTP, side_effect=[_resp(401, {}), token, _resp(200, [])]) as http:
            self.assertIsNone(_find_relation_by_email(self.config, "a@example.com"))
        self.assertEqual(http.call_count, 3)  # aanroep, token, nog één keer

    def test_tweede_401_stopt_zonder_lus(self) -> None:
        token = _resp(200, {"access_token": "nieuw", "expires_in": 3600})
        with patch(_HTTP, side_effect=[_resp(401, {}), token, _resp(401, {})]) as http:
            with self.assertRaises(AccountingSyncError):
                _find_relation_by_email(self.config, "a@example.com")
        self.assertEqual(http.call_count, 3)


class LimitAndOutageTests(FoutmatrixBase):
    def test_429_wordt_niet_herhaald(self) -> None:
        with patch(_HTTP, return_value=_resp(429, {}, "Too many")) as http:
            with self.assertRaises(AccountingSyncError):
                _find_relation_by_email(self.config, "a@example.com")
        self.assertEqual(http.call_count, 1)
        self.assertEqual(self._errors_today(), 1)

    def test_500_bij_boeken_wordt_niet_herhaald(self) -> None:
        payment = {
            "entry_number": 90_000_001,
            "kind": "payment",
            "group": "mollie",
            "amount": Decimal("10.00"),
            "money_date": date(2026, 12, 2),
            "invoice_number": "F-1",
            "sales_entry_id": VERKOOP,
        }
        with patch(_HTTP, side_effect=[_resp(200, []), _resp(500, None, "kapot")]) as http:
            with self.assertRaises(AccountingSyncError):
                sp.push_receipt(self.config, payment)
        self.assertEqual(http.call_count, 2)  # opzoeken, één keer boeken

    def test_time_out_een_aanroep_en_geteld(self) -> None:
        with patch(_HTTP, side_effect=requests.Timeout("traag")) as http:
            with self.assertRaises((AccountingSyncError, requests.RequestException)):
                _find_relation_by_email(self.config, "a@example.com")
        self.assertEqual(http.call_count, 1)
        self.assertEqual(self._errors_today(), 1)


class DoubleRunTests(FoutmatrixBase):
    def test_ontvangst_die_intussen_geboekt_is_gaat_niet_nog_eens(self) -> None:
        """Een tweede run die dezelfde ontvangst pakt nadat de eerste hem boekte: geen aanroep."""
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="F-1",
            invoice_date=date(2026, 12, 2),
            due_date=date(2026, 12, 2) + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0"),
            total_incl_vat=Decimal("10.00"),
        )
        receipt = InvoiceReceipt.objects.create(
            tenant_id=self.tenant.pk,
            invoice=invoice,
            kind="payment",
            source_ref="tr_1",
            group="mollie",
            amount=Decimal("10.00"),
            money_date=date(2026, 12, 2),
            provider="snelstart",
        )
        receipt.mark_booked("al-geboekt")
        provider = MagicMock()
        self.assertIsNone(aps._book_receipt_once(self.config, provider, invoice, receipt.pk))
        provider.push_invoice_payment.assert_not_called()

    def test_open_ontvangst_wordt_een_keer_geboekt(self) -> None:
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="F-2",
            invoice_date=date(2026, 12, 2),
            due_date=date(2026, 12, 2) + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0"),
            total_incl_vat=Decimal("10.00"),
        )
        receipt = InvoiceReceipt.objects.create(
            tenant_id=self.tenant.pk,
            invoice=invoice,
            kind="payment",
            source_ref="tr_2",
            group="mollie",
            amount=Decimal("10.00"),
            money_date=date(2026, 12, 2),
            provider="snelstart",
        )
        provider = MagicMock()
        provider.push_invoice_payment.return_value = "mem-1"
        booked = aps._book_receipt_once(self.config, provider, invoice, receipt.pk)
        self.assertIsNotNone(booked)
        self.assertIsNone(aps._book_receipt_once(self.config, provider, invoice, receipt.pk))
        provider.push_invoice_payment.assert_called_once()
