"""Kassa-upsell en baliewijziging bewaren de taal van de klant (COMMIT_53).

Beide kassapaden lopen via `OrderEditService` (C51): een toegevoegde productregel krijgt
de getoonde namen in de ordertaal, een aantalswijziging aan de balie houdt de bestaande
vastlegging. De taal van de medewerker telt nooit mee.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from django.utils import translation

from core.translation_content import object_source_hash
from kassa.services.afhaal_edit import update_pickup_order_lines
from kassa.tests_upsell import _UpsellTestBase
from orders.models import Order
from orders.models.language_snapshot import SNAPSHOT_RECORDED
from products.models import ProductOption, ProductOptionTranslation


class KassaOrderLineLanguageTests(_UpsellTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.gesneden = ProductOption.objects.create(
            product=self.brood, name="Gesneden", price_adjustment=Decimal("0.50")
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

    def upsell(self, order: Order) -> dict[str, object]:
        lines = [
            {"product_id": self.brood.pk, "quantity": 2, "selected_option_ids": [self.gesneden.pk]}
        ]
        # Een Duitstalige medewerker staat aan de kassa.
        with translation.override("de"):
            return self._upsell(order, lines=lines, key=uuid4())

    def test_german_staff_adds_to_french_order_without_language_leak(self) -> None:
        french = self._pickup_order()
        Order.objects.filter(pk=french.pk).update(language="fr")
        french.refresh_from_db()
        dutch = self._pickup_order()
        french_result = self.upsell(french)
        dutch_result = self.upsell(dutch)
        line = french.lines.get(product=self.brood)
        self.assertEqual(line.text_snapshot_status, SNAPSHOT_RECORDED)
        self.assertEqual(line.text_snapshot["product"]["text"], "Brood")
        option = line.text_snapshot["options"][0]
        self.assertEqual((option["text"], option["language"]), ("Tranché", "fr"))
        dutch_option = dutch.lines.get(product=self.brood).text_snapshot["options"][0]
        self.assertEqual((dutch_option["text"], dutch_option["language"]), ("Gesneden", "nl"))
        # Bedragen hangen niet van de taal af.
        self.assertEqual(french_result["new_total"], dutch_result["new_total"])

    def test_counter_quantity_change_keeps_the_recorded_snapshot(self) -> None:
        order = self._pickup_order()
        Order.objects.filter(pk=order.pk).update(language="fr")
        order.refresh_from_db()
        self.upsell(order)
        line = order.lines.get(product=self.brood)
        before = line.text_snapshot
        # De vertaling wijzigt later; de historische regel mag niet meebewegen.
        ProductOptionTranslation.objects.filter(pk=self.vertaling.pk).update(
            text="Coupé", translation_version=2
        )
        keep = [
            {"line_id": kept.pk, "quantity": 3 if kept.pk == line.pk else kept.quantity}
            for kept in order.lines.all()
        ]
        with translation.override("de"):
            update_pickup_order_lines(tenant=self.tenant, order_id=order.pk, lines=keep)
        line.refresh_from_db()
        self.assertEqual(line.quantity, 3)
        self.assertEqual(line.text_snapshot, before)
        self.assertEqual(line.text_snapshot_status, SNAPSHOT_RECORDED)
