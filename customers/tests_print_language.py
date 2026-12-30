"""Klantoverzicht-PDF onder een expliciete taal: handmatige print (COMMIT_85)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import Any
from unittest.mock import patch

from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone, translation
from pypdf import PdfReader
from reportlab.platypus import SimpleDocTemplate

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from customers.pdfs.customer_statement_matrix import customer_statement_pdf_in_language
from orders.models import Order, OrderLine
from products.models import Product

DAG = date(2026, 5, 8)


class CustomerStatementPrintLanguageTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        product = Product.objects.create(tenant=self.tenant, name="Pain aux céréales", sku="P1")
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=DAG,
            order_date=timezone.now(),
            total=Decimal("4.50"),
        )
        OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=2,
            unit_price=Decimal("2.25"),
            total_price=Decimal("4.50"),
        )

    def maak(self, language: str) -> HttpResponse:
        return customer_statement_pdf_in_language(
            self.customer, [self.order], DAG, DAG, language=language
        )

    def test_renders_under_the_given_language_and_keeps_content_and_filename(self) -> None:
        gezien: list[str | None] = []
        echte_build = SimpleDocTemplate.build

        def build(doc: Any, *args: Any, **kwargs: Any) -> Any:
            gezien.append(translation.get_language())
            return echte_build(doc, *args, **kwargs)

        with translation.override("fr"), patch.object(SimpleDocTemplate, "build", build):
            duits = self.maak("de")
            self.assertEqual(translation.get_language(), "fr")
            nederlands = self.maak("nl")
        self.assertEqual(gezien, ["de", "nl"])
        self.assertEqual(duits["Content-Disposition"], nederlands["Content-Disposition"])

        def tekst(resp: HttpResponse) -> str:
            return " ".join(p.extract_text() for p in PdfReader(BytesIO(resp.content)).pages)

        self.assertEqual(tekst(duits), tekst(nederlands))
        self.assertIn("Pain aux céréales", tekst(duits))

    def test_manual_print_follows_staff_language_and_leaves_customer_preference(self) -> None:
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.staff.language_preference = "de"
        self.staff.save(update_fields=["language_preference"])
        Customer.objects.filter(pk=self.customer.pk).update(language_preference="fr")
        url = reverse("customers:export_statement_matrix", args=[self.customer.id])
        with patch(
            "customers.pdfs.customer_statement_matrix.customer_statement_pdf_in_language",
            return_value=HttpResponse(b"%PDF", content_type="application/pdf"),
        ) as maker:
            resp = self.client.get(f"{url}?start_date={DAG}&end_date={DAG}")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(maker.call_args.kwargs["language"], "de")
        self.assertEqual(Customer.objects.get(pk=self.customer.pk).language_preference, "fr")
