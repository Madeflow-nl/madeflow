"""Tests voor orders.services.invoice_pay_token (generator + backfill).

PLAN_BITCOIN_FACTUUR_BETALING COMMIT_1. Het token is de enige horde voor de
publieke betaalpagina, dus: onraadbaar, uniek en nooit leeg.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction

from core.test_base import MadeFlowTestCase
from orders.models import Invoice
from orders.services.invoice_pay_token import backfill_pay_tokens, make_pay_token


class MakePayTokenTests(MadeFlowTestCase):
    """De generator levert volle 128-bit entropie, elke keer anders."""

    def test_token_is_32_hex_tekens(self) -> None:
        token = make_pay_token()
        self.assertEqual(len(token), 32)
        self.assertTrue(all(c in "0123456789abcdef" for c in token))

    def test_twee_tokens_zijn_verschillend(self) -> None:
        self.assertNotEqual(make_pay_token(), make_pay_token())


class InvoicePayTokenFieldTests(MadeFlowTestCase):
    """Elke factuur krijgt bij aanmaken een eigen token; dubbel mag niet."""

    def _invoice(self, number: str, **kwargs: object) -> Invoice:
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=number,
            invoice_date=date(2026, 7, 1),
            due_date=date(2026, 7, 15),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("100.00"),
            **kwargs,
        )

    def test_nieuwe_factuur_krijgt_niet_leeg_token(self) -> None:
        invoice = self._invoice("MF-2026-0100")
        invoice.refresh_from_db()
        self.assertEqual(len(invoice.pay_token), 32)

    def test_twee_facturen_krijgen_verschillende_tokens(self) -> None:
        eerste = self._invoice("MF-2026-0101")
        tweede = self._invoice("MF-2026-0102")
        self.assertNotEqual(eerste.pay_token, tweede.pay_token)

    def test_zelfde_token_op_twee_facturen_weigert(self) -> None:
        """Twee facturen op dezelfde betaal-URL is een verkeerd-betaald-risico."""
        eerste = self._invoice("MF-2026-0103")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._invoice("MF-2026-0104", pay_token=eerste.pay_token)


class BackfillPayTokensTests(MadeFlowTestCase):
    """De datamigratie-helper laat geen enkele factuur zonder token achter."""

    def _invoice_zonder_token(self, number: str) -> Invoice:
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=number,
            invoice_date=date(2026, 7, 1),
            due_date=date(2026, 7, 15),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("10.00"),
        )
        # Bestaande facturen van vóór de migratie hebben een lege kolom; de
        # unique-index staat meerdere lege strings niet toe, dus per rij zetten
        # kan alleen zolang er één tegelijk leeg is.
        Invoice.objects.filter(pk=invoice.pk).update(pay_token="")
        invoice.refresh_from_db()
        return invoice

    def test_backfill_vult_lege_tokens_en_telt_ze(self) -> None:
        invoice = self._invoice_zonder_token("MF-2026-0200")

        aantal = backfill_pay_tokens(Invoice)

        self.assertEqual(aantal, 1)
        invoice.refresh_from_db()
        self.assertEqual(len(invoice.pay_token), 32)

    def test_backfill_is_idempotent(self) -> None:
        self._invoice_zonder_token("MF-2026-0201")
        backfill_pay_tokens(Invoice)

        self.assertEqual(backfill_pay_tokens(Invoice), 0)

    def test_backfill_laat_bestaand_token_ongemoeid(self) -> None:
        """Een bestaande betaal-URL mag nooit stilletjes verschuiven."""
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0202",
            invoice_date=date(2026, 7, 1),
            due_date=date(2026, 7, 15),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("10.00"),
        )
        origineel = invoice.pay_token

        backfill_pay_tokens(Invoice)

        invoice.refresh_from_db()
        self.assertEqual(invoice.pay_token, origineel)
