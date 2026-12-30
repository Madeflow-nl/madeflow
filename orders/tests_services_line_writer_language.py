"""Centrale regelwriter bewaart de getoonde namen in de ordertaal (COMMIT_50)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from core.translation_content import object_source_hash
from orders.models import Order, OrderLine, PickupLocation
from orders.models.language_snapshot import SNAPSHOT_RECORDED
from orders.services.checkout_content_version import ShownTextChanged
from orders.services.line_text_snapshot import ShownVersion
from orders.services.order_create import OrderLineInput, create_order
from orders.services.order_line_writer import create_gift_order_line
from products.models import Product, ProductOption, ProductOptionTranslation, ProductPrice


class LineWriterLanguageTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Pain aux céréales", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.gesneden = ProductOption.objects.create(
            product=self.product, name="Gesneden", price_adjustment=Decimal("0.25")
        )
        ProductOptionTranslation.objects.create(
            tenant=self.tenant,
            option=self.gesneden,
            field="name",
            language="fr",
            text="Tranché",
            translation_version=3,
            source_hash=object_source_hash(self.gesneden, "option", "name"),
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True
        )

    def create(self, language: str, **line: Any) -> Order:
        order, _ = create_order(
            customer=self.customer,
            lines=[
                OrderLineInput(
                    product_id=self.product.pk,
                    quantity=2,
                    selected_option_ids=[self.gesneden.pk],
                    **line,
                )
            ],
            fulfilment_type="pickup",
            payment_method="cod",
            tenant=self.tenant,
            pickup_date=timezone.localdate() + timedelta(days=2),
            pickup_location=self.location,
            skip_capacity_check=True,
            language=language,
        )
        return order

    def test_french_order_records_shown_names_and_prices_stay_equal(self) -> None:
        shown = {self.gesneden.pk: ShownVersion("fr", 3)}
        frans = self.create("fr", shown_options=shown).lines.get()
        self.assertEqual(frans.text_snapshot_status, SNAPSHOT_RECORDED)
        self.assertEqual(frans.text_snapshot["product"]["text"], "Pain aux céréales")
        self.assertEqual(frans.text_snapshot["product"]["language"], "nl")
        optie = frans.text_snapshot["options"][0]
        self.assertEqual((optie["text"], optie["language"], optie["version"]), ("Tranché", "fr", 3))
        nederlands = self.create("nl").lines.get()
        self.assertEqual(nederlands.text_snapshot["options"][0]["text"], "Gesneden")
        for veld in ("unit_price", "unit_price_incl", "total_price", "total_tax", "tax_rate"):
            self.assertEqual(getattr(frans, veld), getattr(nederlands, veld), veld)
        self.assertEqual(frans.selected_options, nederlands.selected_options)

    def test_text_changed_between_check_and_write_rolls_back_the_whole_order(self) -> None:
        # Het mandje toonde versie 2; de vertaling is intussen versie 3.
        stale = {self.gesneden.pk: ShownVersion("fr", 2)}
        before = Order.objects.count()
        with self.assertRaises(ShownTextChanged) as caught:
            self.create("fr", shown_options=stale)
        self.assertEqual(caught.exception.lines, [0])
        self.assertEqual(Order.objects.count(), before)
        self.assertFalse(OrderLine.objects.filter(product=self.product).exists())

    def test_gift_line_records_the_literal_name(self) -> None:
        order = self.create("en")
        gift = create_gift_order_line(order, self.product, self.price_category)
        self.assertEqual(gift.text_snapshot_status, SNAPSHOT_RECORDED)
        self.assertEqual(gift.text_snapshot["product"]["text"], "Pain aux céréales")
        self.assertEqual(gift.text_snapshot["options"], [])
