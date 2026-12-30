"""Ordertaal en historisch regelsnapshotcontract (COMMIT_47)."""

from __future__ import annotations

import importlib
from datetime import date
from decimal import Decimal
from typing import Any

from django.db import IntegrityError, migrations, transaction
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from core.translation_content import object_source_hash
from orders.models import Order, OrderLine
from orders.models.language_snapshot import (
    SNAPSHOT_LEGACY_NL,
    SNAPSHOT_RECORDED,
    TextSnapshotError,
    validate_text_snapshot,
)
from products.models import Product


def entry(text: str, language: str = "nl", **changes: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "text": text,
        "language": language,
        "source_hash": "",
        "version": None,
    }
    values.update(changes)
    return values


class LanguageSnapshotTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Pain aux céréales",
            description="Desem met zaden.",
            vat_category=self.vat_laag,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            production_date=date(2026, 11, 9),
            total=Decimal("4.50"),
        )

    def line(self, **changes: Any) -> OrderLine:
        values: dict[str, Any] = {
            "order": self.order,
            "product": self.product,
            "quantity": 1,
            "unit_price": Decimal("4.50"),
        }
        values.update(changes)
        return OrderLine.objects.create(**values)

    def test_migration_is_purely_additive(self) -> None:
        module = importlib.import_module("orders.migrations.0096_language_snapshots")
        allowed = (migrations.AddField, migrations.AddConstraint)
        for operation in module.Migration.operations:
            with self.subTest(operation=operation.describe()):
                self.assertIsInstance(operation, allowed)

    def test_existing_orders_and_lines_stay_dutch_without_proof(self) -> None:
        line = self.line()
        self.assertEqual(Order.objects.get(pk=self.order.pk).language, "nl")
        stored = OrderLine.objects.get(pk=line.pk)
        self.assertEqual(
            (stored.text_snapshot_status, stored.text_snapshot), (SNAPSHOT_LEGACY_NL, {})
        )
        # Nooit aangevuld uit actuele content: de productnaam staat niet in de snapshot.
        self.assertNotIn("Pain aux céréales", str(stored.text_snapshot))

    def test_french_screen_with_dutch_source_text_is_distinguishable(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(language="fr")
        snapshot = {
            "product": entry("Pain aux céréales"),
            "options": [
                entry(
                    "Tranché",
                    "fr",
                    source_hash=object_source_hash(self.product, "product", "description"),
                    version=2,
                )
            ],
        }
        line = self.line(text_snapshot=snapshot, text_snapshot_status=SNAPSHOT_RECORDED)
        stored = OrderLine.objects.select_related("order").get(pk=line.pk)
        self.assertEqual(stored.order.language, "fr")
        self.assertEqual(stored.text_snapshot["product"]["language"], "nl")
        self.assertEqual(stored.text_snapshot["options"][0]["version"], 2)

    def test_recorded_snapshot_must_fit_the_contract(self) -> None:
        bad: tuple[tuple[str, Any], ...] = (
            ("missing_product", {}),
            ("unknown_key", {"product": entry("x"), "price": "1.00"}),
            ("empty_text", {"product": entry("  ")}),
            ("unsupported_language", {"product": entry("x", "es")}),
            ("version_on_source", {"product": entry("x", version=1)}),
            ("invalid_version", {"product": entry("x", "en", source_hash="a" * 64, version=0)}),
            ("invalid_source_hash", {"product": entry("x", "en", source_hash="nope", version=1)}),
            ("options_shape", {"product": entry("x"), "options": {}}),
            ("entry_shape", {"product": {"text": "x"}}),
        )
        for code, data in bad:
            with self.subTest(code=code):
                with self.assertRaises(TextSnapshotError) as caught:
                    validate_text_snapshot(data)
                self.assertEqual(caught.exception.code, code)
                with self.assertRaises(TextSnapshotError):
                    self.line(text_snapshot=data, text_snapshot_status=SNAPSHOT_RECORDED)
        self.assertFalse(OrderLine.objects.exists())

    def test_database_refuses_unknown_language_or_status(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            Order.objects.filter(pk=self.order.pk).update(language="es")
        line = self.line()
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrderLine.objects.filter(pk=line.pk).update(text_snapshot_status="guessed")
