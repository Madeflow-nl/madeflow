"""Nieuwe regels bij een orderwijziging krijgen de taal van de order (COMMIT_51)."""

from __future__ import annotations

from decimal import Decimal

from core.translation_content import object_source_hash
from orders.models import Order
from orders.models.language_snapshot import SNAPSHOT_RECORDED
from orders.services.order_edit import OrderEditService
from orders.services.order_edit_snapshot import snapshot_voor_nieuwe_regel
from orders.tests_order_edit_lines_api import OrderLinesUpdateTestBase
from products.models import ProductOption, ProductOptionTranslation


class OrderEditLanguageTests(OrderLinesUpdateTestBase):
    def setUp(self) -> None:
        super().setUp()
        Order.objects.filter(pk=self.order.pk).update(language="fr")
        self.order.refresh_from_db()
        self.gesneden = ProductOption.objects.create(
            product=self.product_b, name="Gesneden", price_adjustment=Decimal("0.50")
        )
        self.vertaling = ProductOptionTranslation.objects.create(
            tenant=self.tenant,
            option=self.gesneden,
            field="name",
            language="fr",
            text="Tranché",
            translation_version=1,
            source_hash=object_source_hash(self.gesneden, "option", "name"),
        )

    def test_added_line_gets_order_language_not_staff_language(self) -> None:
        # Een Duitstalige medewerker wijzigt een Franse order: de regel volgt de order.
        OrderEditService().add_order_line(
            self.order, self.product_b.id, 1, selected_option_ids=[self.gesneden.id]
        )
        line = self.order.lines.get(product=self.product_b)
        self.assertEqual(line.text_snapshot_status, SNAPSHOT_RECORDED)
        self.assertEqual(line.text_snapshot["product"]["text"], self.product_b.name)
        option = line.text_snapshot["options"][0]
        self.assertEqual(
            (option["text"], option["language"], option["version"]), ("Tranché", "fr", 1)
        )

    def test_quantity_change_and_merge_keep_the_historical_snapshot(self) -> None:
        service = OrderEditService()
        service.add_order_line(
            self.order, self.product_b.id, 1, selected_option_ids=[self.gesneden.id]
        )
        line = self.order.lines.get(product=self.product_b)
        before = line.text_snapshot
        ProductOptionTranslation.objects.filter(pk=self.vertaling.pk).update(
            text="Coupé", translation_version=2
        )
        service.add_order_line(
            self.order, self.product_b.id, 1, selected_option_ids=[self.gesneden.id]
        )
        line.refresh_from_db()
        self.assertEqual((line.quantity, line.text_snapshot), (2, before))
        legacy = self.order.lines.get(product=self.product)
        service.update_order_lines_for_customer(
            self.order, [(self.product.id, legacy.quantity + 1), (self.product_b.id, 2)]
        )
        legacy.refresh_from_db()
        self.assertNotEqual(legacy.text_snapshot_status, SNAPSHOT_RECORDED)

    def test_customer_edit_new_product_gets_snapshot_and_dutch_fallback(self) -> None:
        legacy = self.order.lines.get(product=self.product)
        OrderEditService().update_order_lines_for_customer(
            self.order, [(self.product.id, legacy.quantity), (self.product_b.id, 2)]
        )
        added = self.order.lines.get(product=self.product_b)
        self.assertEqual(added.text_snapshot_status, SNAPSHOT_RECORDED)
        self.assertEqual(added.text_snapshot["options"], [])
        velden = snapshot_voor_nieuwe_regel(self.order, self.product_b, [{"id": self.gesneden.id}])
        ProductOptionTranslation.objects.filter(pk=self.vertaling.pk).delete()
        fallback = snapshot_voor_nieuwe_regel(
            self.order, self.product_b, [{"id": self.gesneden.id}]
        )["text_snapshot"]["options"][0]
        self.assertEqual(velden["text_snapshot"]["options"][0]["language"], "fr")
        self.assertEqual((fallback["text"], fallback["language"]), ("Gesneden", "nl"))
