"""Vrije namen blijven letterlijk leesbaar in klant- en productie-export."""

from datetime import date
from decimal import Decimal
from io import BytesIO

from django.utils import timezone
from pypdf import PdfReader

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Address
from customers.pdfs.customer_statement_matrix import build_customer_statement_matrix_pdf_response
from orders.models import Order, OrderLine
from products.models import Product


class CustomerStatementTextTests(FrozenTimeMixin, MadeFlowTestCase):
    def test_namen_met_haakjes_en_ampersands_blijven_letterlijk(self) -> None:
        day = date(2026, 5, 8)
        product = Product.objects.create(tenant=self.tenant, name="Brood", sku="P1")
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=day,
            order_date=timezone.now(),
            total=Decimal("2"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=Decimal("2"),
            total_price=Decimal("2"),
        )
        for value in ("Test <b>naam</b>", "Test <b>naam", "Test & Zoon", "Gewone naam"):
            for populated in (False, True):
                with self.subTest(value=value, populated=populated):
                    self.customer.name = value
                    Address.objects.update_or_create(
                        customer=self.customer,
                        kind=Address.KIND_BILLING,
                        defaults={"company": value},
                    )
                    product.name = value
                    product.save(update_fields=["name"])
                    response = build_customer_statement_matrix_pdf_response(
                        self.customer, [order] if populated else [], day, day
                    )
                    text = " ".join(
                        p.extract_text() for p in PdfReader(BytesIO(response.content)).pages
                    )
                    self.assertGreaterEqual(text.count(value), 3 if populated else 2)
