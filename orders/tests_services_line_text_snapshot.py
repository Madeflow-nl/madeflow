"""Eén maker voor naam- en taalsnapshots van een orderregel (COMMIT_48)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash
from orders.models import Order, OrderLine
from orders.models.language_snapshot import SNAPSHOT_RECORDED, TextSnapshotError
from orders.services.line_text_snapshot import ShownVersion, build_line_text_snapshot
from products.models import Product, ProductOption, ProductOptionTranslation


class LineTextSnapshotTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Pain aux céréales", vat_category=self.vat_laag
        )
        self.variant = Product.objects.create(
            tenant=self.tenant,
            name="Pain aux céréales 800 g",
            parent=self.product,
            variant_name="800 g",
            vat_category=self.vat_laag,
        )
        self.gesneden = ProductOption.objects.create(product=self.product, name="Gesneden")
        self.heel = ProductOption.objects.create(product=self.product, name="Heel")
        ProductOptionTranslation.objects.create(
            tenant=self.tenant,
            option=self.gesneden,
            field="name",
            language="en",
            text="Sliced",
            translation_version=2,
            source_hash=object_source_hash(self.gesneden, "option", "name"),
        )

    def build(self, **changes: object) -> dict[str, Any]:
        values: dict[str, Any] = {
            "tenant": self.tenant,
            "order_language": "en",
            "product": self.variant,
            "options": [self.gesneden, self.heel],
        }
        values.update(changes)
        return build_line_text_snapshot(**values)

    def test_names_stay_literal_and_options_follow_the_order_language(self) -> None:
        snapshot = self.build()
        self.assertEqual(
            (snapshot["product"]["text"], snapshot["product"]["language"]),
            ("Pain aux céréales", "nl"),
        )
        self.assertEqual(snapshot["variant"]["text"], "800 g")
        sliced, heel = snapshot["options"]
        self.assertEqual(
            (sliced["text"], sliced["language"], sliced["version"]), ("Sliced", "en", 2)
        )
        self.assertEqual((heel["text"], heel["language"], heel["version"]), ("Heel", "nl", None))
        dutch = self.build(order_language="nl")
        self.assertEqual([o["text"] for o in dutch["options"]], ["Gesneden", "Heel"])

    def test_stale_translation_gives_current_dutch_and_snapshot_is_a_copy(self) -> None:
        ProductOption.objects.filter(pk=self.gesneden.pk).update(name="Gesneden in plakken")
        self.gesneden.refresh_from_db()
        snapshot = self.build(options=[self.gesneden])
        self.assertEqual(
            snapshot["options"][0],
            {
                "text": "Gesneden in plakken",
                "language": "nl",
                "source_hash": object_source_hash(self.gesneden, "option", "name"),
                "version": None,
            },
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            production_date=date(2026, 11, 9),
            total=Decimal("4.50"),
            language="en",
        )
        line = OrderLine.objects.create(
            order=order,
            product=self.variant,
            quantity=1,
            unit_price=Decimal("4.50"),
            text_snapshot=snapshot,
            text_snapshot_status=SNAPSHOT_RECORDED,
        )
        Product.objects.filter(pk=self.product.pk).update(name="Zadenbrood")
        ProductOption.objects.filter(pk=self.gesneden.pk).update(name="Plakjes")
        line.refresh_from_db()
        self.assertEqual(line.text_snapshot["product"]["text"], "Pain aux céréales")
        self.assertEqual(line.text_snapshot["options"][0]["text"], "Gesneden in plakken")

    def test_foreign_tenant_option_or_language_is_refused(self) -> None:
        other = Product.objects.create(tenant=self.other_tenant, name="Spelt")
        vreemd = ProductOption.objects.create(product=other, name="Gesneden")
        for changes, code in (
            ({"product": other, "options": []}, "tenant_mismatch"),
            ({"options": [vreemd]}, "option_mismatch"),
            ({"order_language": "es"}, "unsupported_language"),
        ):
            with self.subTest(code=code), self.assertRaises(TextSnapshotError) as caught:
                self.build(**changes)
            self.assertEqual(caught.exception.code, code)

    def test_shown_versions_must_match_what_the_server_would_show_now(self) -> None:
        shown = {
            self.gesneden.pk: ShownVersion("en", 2),
            self.heel.pk: ShownVersion("nl", None),
        }
        self.assertEqual(self.build(shown_options=shown)["options"][0]["text"], "Sliced")
        for wrong in (
            {**shown, self.gesneden.pk: ShownVersion("en", 1)},
            {self.heel.pk: ShownVersion("nl", None)},
        ):
            with self.subTest(wrong=wrong), self.assertRaises(TextSnapshotError) as caught:
                self.build(shown_options=wrong)
            self.assertEqual(caught.exception.code, "shown_text_changed")
        ProductOption.objects.filter(pk=self.gesneden.pk).update(name="Gesneden in plakken")
        self.gesneden.refresh_from_db()
        with self.assertRaises(TextSnapshotError):
            self.build(shown_options=shown)

    def test_one_query_for_options_none_for_a_plain_product(self) -> None:
        with self.assertNumQueries(1):
            self.build(product=self.product)
        with self.assertNumQueries(0):
            self.build(product=self.product, options=[])

    def test_variant_name_without_parent_stays_on_the_line(self) -> None:
        # Besluit 2a: "Tarwebloem (5 kg)" blijft, ook zonder hoofdproduct; een gewoon
        # product zonder variantnaam krijgt geen variant.
        los = Product.objects.create(
            tenant=self.tenant, name="Tarwebloem", variant_name="5 kg", vat_category=self.vat_laag
        )
        snapshot = self.build(product=los, options=[])
        self.assertEqual(snapshot["product"]["text"], "Tarwebloem")
        self.assertEqual(snapshot["variant"]["text"], "5 kg")
        self.assertNotIn("variant", self.build(product=self.product, options=[]))
