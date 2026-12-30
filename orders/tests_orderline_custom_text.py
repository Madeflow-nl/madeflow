"""Tests voor OrderLine.custom_text + custom_text_fee snapshot-velden.

COMMIT_2 van PLAN_TEKST_OP_PRODUCT: dekt de twee nieuwe velden op OrderLine
(custom_text, custom_text_fee). Geen pricing-logica hier (komt in COMMIT_5);
dit zijn pure model-tests die default-waarden en max-length verifiëren.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine
from products.models import Product


class OrderLineCustomTextFieldsTests(MadeFlowTestCase):
    """Unit tests voor de nieuwe OrderLine-velden."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(name="Chocoladetaart", tenant=self.tenant)
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )

    def _make_line(self, **kwargs: object) -> OrderLine:
        defaults = {
            "order": self.order,
            "product": self.product,
            "quantity": 1,
            "unit_price": Decimal("10.00"),
            "total_price": Decimal("10.00"),
        }
        defaults.update(kwargs)
        return OrderLine.objects.create(**defaults)

    def test_default_custom_text_is_none(self) -> None:
        """Nieuwe OrderLine heeft custom_text=None zonder opgave."""
        line = self._make_line()
        self.assertIsNone(line.custom_text)

    def test_default_custom_text_fee_is_zero(self) -> None:
        """Nieuwe OrderLine heeft custom_text_fee=Decimal('0.00') zonder opgave."""
        line = self._make_line()
        self.assertEqual(line.custom_text_fee, Decimal("0.00"))

    def test_accepts_custom_text(self) -> None:
        """custom_text accepteert tekst tot max_length=500."""
        line = self._make_line(custom_text="Gefeliciteerd Sarah")
        line.refresh_from_db()
        self.assertEqual(line.custom_text, "Gefeliciteerd Sarah")

    def test_accepts_max_length_500(self) -> None:
        """custom_text accepteert exact 500 tekens."""
        long_text = "x" * 500
        line = self._make_line(custom_text=long_text)
        line.full_clean()  # Geen ValidationError op 500
        self.assertEqual(len(line.custom_text or ""), 500)

    def test_rejects_above_max_length(self) -> None:
        """custom_text van 501 tekens faalt full_clean op max_length=500.

        Geen DB-insert (PostgreSQL enforce't varchar(500) en zou een
        DataError gooien voor we bij full_clean komen). In-memory model
        + full_clean test de Django-validator op het veld.
        """
        line = OrderLine(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
            custom_text="x" * 501,
        )
        with self.assertRaises(ValidationError):
            line.full_clean()

    def test_accepts_custom_text_fee(self) -> None:
        """custom_text_fee accepteert positief decimal-bedrag."""
        line = self._make_line(custom_text="iets", custom_text_fee=Decimal("2.50"))
        line.refresh_from_db()
        self.assertEqual(line.custom_text_fee, Decimal("2.50"))

    def test_rejects_negative_fee(self) -> None:
        """custom_text_fee mag niet negatief zijn (MinValueValidator)."""
        line = self._make_line(custom_text_fee=Decimal("-1.00"))
        with self.assertRaises(ValidationError):
            line.full_clean()
