"""Factuurregels lezen het bewijs op de orderregel, niet het actuele product (COMMIT_63)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Invoice, Order, OrderLine
from orders.models.language_snapshot import (
    LITERAL_FREE_LINE,
    SNAPSHOT_LEGACY_NL,
    SNAPSHOT_LITERAL,
    SNAPSHOT_RECORDED,
)
from orders.services.invoice_line_text import InvoiceLineText, invoice_line_text
from orders.services.invoice_service import create_collected_invoice, create_invoice_for_order
from orders.services.line_text_snapshot import build_line_text_snapshot
from products.models import Product


class InvoiceLineLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Pain aux céréales", vat_category=self.vat_laag
        )
        self.groot = Product.objects.create(
            tenant=self.tenant,
            name="Pain aux céréales - Groot",
            parent=self.brood,
            variant_name="Groot",
            vat_category=self.vat_laag,
        )

    def order(self, language: str) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            pickup_date=date(2026, 3, 10),
            total=Decimal("10.00"),
            billing_name=self.customer.name,
            billing_email="klant@example.com",
            billing_address_1="Teststraat 1",
            billing_postcode="1234 AB",
            billing_city="Teststad",
            language=language,
        )

    def line(self, order: Order, product: Product | None, **extra: Any) -> OrderLine:
        values: dict[str, Any] = {
            "order": order,
            "product": product,
            "quantity": 2,
            "unit_price": Decimal("5.00"),
            "total_price": Decimal("10.00"),
            "total_tax": Decimal("0.90"),
            "tax_rate": Decimal("0.0900"),
        }
        if product is not None and extra.pop("recorded", True):
            values["text_snapshot"] = build_line_text_snapshot(
                tenant=self.tenant, order_language=order.language, product=product
            )
            values["text_snapshot_status"] = SNAPSHOT_RECORDED
        values.update(extra)
        return OrderLine.objects.create(**values)

    def items(self, invoice: Invoice) -> list[dict[str, Any]]:
        return [item for item in invoice.line_items if item.get("type") != "order_header"]

    def test_later_product_edit_never_changes_the_invoice_line(self) -> None:
        order = self.order("fr")
        self.line(order, self.groot)
        Product.objects.filter(pk=self.brood.pk).update(name="Zadenbrood")
        Product.objects.filter(pk=self.groot.pk).update(name="Zadenbrood - XL", variant_name="XL")
        item = self.items(create_invoice_for_order(order, self.tenant))[0]
        self.assertEqual(item["product_name"], "Pain aux céréales (Groot)")
        self.assertEqual((item["text_language"], item["text_status"]), ("nl", SNAPSHOT_RECORDED))

    def test_legacy_line_falls_back_to_current_dutch_name_explicitly(self) -> None:
        line = self.line(self.order("nl"), self.brood, recorded=False)
        self.assertEqual(line.text_snapshot_status, SNAPSHOT_LEGACY_NL)
        self.assertEqual(
            invoice_line_text(line),
            InvoiceLineText("Pain aux céréales", "nl", SNAPSHOT_LEGACY_NL),
        )

    def test_free_line_stays_literal_without_language(self) -> None:
        line = self.line(
            self.order("de"),
            None,
            line_description="Taart met eigen tekst",
            text_snapshot=LITERAL_FREE_LINE,
            text_snapshot_status=SNAPSHOT_LITERAL,
        )
        self.assertEqual(
            invoice_line_text(line),
            InvoiceLineText("Taart met eigen tekst", None, SNAPSHOT_LITERAL),
        )

    def test_collected_invoice_keeps_mixed_history_and_amounts(self) -> None:
        fr, oud = self.order("fr"), self.order("nl")
        self.line(fr, self.groot)
        self.line(oud, self.brood, recorded=False)
        invoice = create_collected_invoice([fr, oud], self.tenant)
        statuses = {(i["product_name"], i["text_status"]) for i in self.items(invoice)}
        self.assertEqual(
            statuses,
            {
                ("Pain aux céréales (Groot)", SNAPSHOT_RECORDED),
                ("Pain aux céréales", SNAPSHOT_LEGACY_NL),
            },
        )
        headers = [i for i in invoice.line_items if i.get("type") == "order_header"]
        self.assertEqual(len(headers), 2)
        nl, nl2 = self.order("nl"), self.order("nl")
        self.line(nl, self.groot, recorded=False)
        self.line(nl2, self.brood, recorded=False)
        dutch = create_collected_invoice([nl, nl2], self.tenant)
        self.assertEqual(
            (invoice.total_excl_vat, invoice.total_vat, invoice.vat_breakdown),
            (dutch.total_excl_vat, dutch.total_vat, dutch.vat_breakdown),
        )
