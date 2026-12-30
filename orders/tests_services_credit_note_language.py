"""Creditfactuur kopieert de oorspronkelijke documenttaal en regelherkomst (COMMIT_64)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Invoice, Order, OrderLine
from orders.models.language_snapshot import SNAPSHOT_RECORDED
from orders.services.credit_note_service import create_credit_note
from orders.services.invoice_service import create_invoice_for_order
from orders.services.line_text_snapshot import build_line_text_snapshot
from products.models import Product


class CreditNoteLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Pain aux céréales", vat_category=self.vat_laag
        )

    def invoice(self, language: str, recorded: bool = True) -> Invoice:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            pickup_date=date(2026, 3, 10),
            total=Decimal("13.75"),
            billing_name=self.customer.name,
            billing_email="klant@example.com",
            billing_address_1="Teststraat 1",
            billing_postcode="1234 AB",
            billing_city="Teststad",
            language=language,
        )
        values: dict[str, Any] = {
            "order": order,
            "product": self.product,
            "quantity": 3,
            "unit_price": Decimal("4.585"),
            "total_price": Decimal("13.76"),
            "total_tax": Decimal("1.24"),
            "tax_rate": Decimal("0.0900"),
        }
        if recorded:
            values["text_snapshot"] = build_line_text_snapshot(
                tenant=self.tenant, order_language=language, product=self.product
            )
            values["text_snapshot_status"] = SNAPSHOT_RECORDED
        OrderLine.objects.create(**values)
        invoice = create_invoice_for_order(order, self.tenant)
        Invoice.objects.filter(pk=invoice.pk).update(sent_at=timezone.now())
        invoice.refresh_from_db()
        return invoice

    def test_partial_credit_keeps_french_after_german_preference(self) -> None:
        original = self.invoice("fr")
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["language_preference"])
        Product.objects.filter(pk=self.product.pk).update(name="Zadenbrood")
        credit = create_credit_note(original, [{"line_index": 0, "new_quantity": 2}], "Eén te veel")
        self.assertEqual(credit.language, "fr")
        line = credit.line_items[0]
        self.assertEqual(line["quantity"], -1)
        self.assertEqual(line["product_name"], "Pain aux céréales")
        self.assertEqual((line["text_language"], line["text_status"]), ("nl", SNAPSHOT_RECORDED))

    def test_earlier_partial_credits_and_rest_rounding_stay_exact(self) -> None:
        original = self.invoice("en")
        # Elke correctie is een nieuwe hoeveelheid ten opzichte van de factuur: telkens 1 stuk.
        first = create_credit_note(original, [{"line_index": 0, "new_quantity": 2}], "Deel 1")
        second = create_credit_note(original, [{"line_index": 0, "new_quantity": 2}], "Deel 2")
        third = create_credit_note(original, [{"line_index": 0, "new_quantity": 2}], "Deel 3")
        totals = sum(Decimal(c.line_items[0]["line_total"]) for c in (first, second, third))
        self.assertEqual(totals, -Decimal(original.line_items[0]["line_total"]))
        self.assertEqual({c.language for c in (first, second, third)}, {"en"})

    def test_legacy_invoice_line_gets_no_invented_metadata(self) -> None:
        original = self.invoice("nl", recorded=False)
        legacy = dict(original.line_items[0])
        legacy.pop("text_language")
        legacy.pop("text_status")
        Invoice.objects.filter(pk=original.pk).update(line_items=[legacy])
        original.refresh_from_db()
        credit = create_credit_note(original, [{"line_index": 0, "new_quantity": 0}], "Alles")
        self.assertEqual(credit.language, "nl")
        self.assertNotIn("text_language", credit.line_items[0])
        self.assertNotIn("text_status", credit.line_items[0])
