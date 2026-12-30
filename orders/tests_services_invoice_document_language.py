"""Factuurtaal wordt bij aanmaken bevroren (COMMIT_62).

Eén order: de ordertaal. Verzamelfactuur: de voorkeur van de klant op het factuurmoment,
langs de vrijgaveregel. Bedragen, btw en nummering hangen nooit van de taal af; oude
documenten blijven NL en worden niet opnieuw gemaakt.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Invoice, Order, OrderLine
from orders.services.invoice_language import factuurtaal
from orders.services.invoice_service import create_collected_invoice, create_invoice_for_order
from products.models import Product


class InvoiceDocumentLanguageTests(MadeFlowTestCase):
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

    def order(self, language: str, **extra: Any) -> Order:
        order = Order.objects.create(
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
            **extra,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.83"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def totalen(self, invoice: Invoice) -> tuple[Any, ...]:
        return (invoice.total_excl_vat, invoice.total_vat, invoice.total_incl_vat)

    def test_single_order_invoice_takes_the_order_language(self) -> None:
        fr = create_invoice_for_order(self.order("fr"), self.tenant)
        nl = create_invoice_for_order(self.order("nl"), self.tenant)
        self.assertEqual((fr.language, nl.language), ("fr", "nl"))
        self.assertEqual(self.totalen(fr), self.totalen(nl))
        self.assertEqual(fr.line_items[0]["quantity"], nl.line_items[0]["quantity"])

    def test_collected_invoice_uses_customer_preference_and_keeps_totals(self) -> None:
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["language_preference"])
        orders = [self.order("fr"), self.order("de")]
        invoice = create_collected_invoice(orders, self.tenant)
        dutch = create_collected_invoice([self.order("nl"), self.order("nl")], self.tenant)
        self.assertEqual((invoice.language, dutch.language), ("de", "de"))
        self.assertEqual(self.totalen(invoice), self.totalen(dutch))
        self.assertEqual(invoice.vat_breakdown, dutch.vat_breakdown)
        self.tenant.language_pack = "nl"
        self.tenant.save()
        self.assertEqual(factuurtaal(orders, self.tenant), "nl")

    def test_language_is_frozen_after_creation(self) -> None:
        invoice = create_invoice_for_order(self.order("en"), self.tenant)
        self.customer.language_preference = "fr"
        self.customer.save(update_fields=["language_preference"])
        invoice.refresh_from_db()
        self.assertEqual(invoice.language, "en")
        invoice.language = "fr"
        with self.assertRaises(ValueError):
            invoice.save()
        invoice.is_paid = True
        invoice.save(update_fields=["is_paid"])
        self.assertEqual(Invoice.objects.get(pk=invoice.pk).language, "en")
