"""Gecontroleerde productvertalingen toepassen (COMMIT_36)."""

from __future__ import annotations

import threading
from decimal import Decimal
from typing import Any
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import OperationalError, connection, transaction
from django.test import TransactionTestCase

from core.models import ActivityLog, Tenant
from core.services import translation_import as kern
from core.services.translation_import import TranslationImportError, TranslationImportItem
from core.test_base import TwoTenantTestCase
from core.test_utils import delete_all_tenants
from core.translation_content import object_source_hash
from products.models import (
    Product,
    ProductCategory,
    ProductCategoryTranslation,
    ProductOption,
    ProductOptionTranslation,
    ProductPrice,
    ProductTranslation,
)
from products.services.translation_import import import_product_translations


class ProductTranslationImportTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.owner = User.objects.create_superuser(
            "platform", password="x-wachtwoord-1"
        )  # noqa: S106
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Desem",
            sku="DES",
            description="Desembrood van 800 g.",
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("4.50")
        )
        self.category = ProductCategory.objects.create(tenant=self.tenant, name="Brood", slug="b")
        self.option = ProductOption.objects.create(product=self.product, name="Gesneden")
        other = Product.objects.create(tenant=self.other_tenant, name="Spelt", description="Spelt.")
        self.other_product = other

    def item(
        self, source: Any, kind: str, veld: str, text: str = "", **changes: Any
    ) -> TranslationImportItem:
        values: dict[str, Any] = {
            "kind": kind,
            "object_id": source.pk,
            "field": veld,
            "language": "en",
            "source_hash": object_source_hash(source, kind, veld),
            "translation_version": 1,
            "text": text,
        }
        values.update(changes)
        return TranslationImportItem(**values)

    def items(self) -> list[TranslationImportItem]:
        return [
            self.item(self.product, "product", "description", "Sourdough loaf of 800 g."),
            self.item(self.category, "category", "name", "Bread"),
            self.item(self.option, "option", "name", "Sliced"),
        ]

    def run_import(self, items: list[TranslationImportItem], dry_run: bool = False) -> Any:
        return import_product_translations(
            tenant=self.tenant, actor=self.owner, items=items, dry_run=dry_run
        )

    def stored(self) -> int:
        return (
            ProductTranslation.objects.count()
            + ProductCategoryTranslation.objects.count()
            + ProductOptionTranslation.objects.count()
        )

    def test_dry_run_writes_nothing_but_reports_the_plan(self) -> None:
        result = self.run_import(self.items(), dry_run=True)
        self.assertEqual((result.created, result.updated, result.unchanged), (3, 0, 0))
        self.assertEqual(self.stored(), 0)
        self.assertFalse(ActivityLog.objects.filter(action="content_vertaling_toegepast").exists())

    def test_import_writes_idempotently_and_audits_each_write(self) -> None:
        self.assertEqual(self.run_import(self.items()).created, 3)
        again = self.run_import(self.items())
        self.assertEqual((again.created, again.unchanged), (0, 3))
        self.assertEqual(self.stored(), 3)
        logs = ActivityLog.objects.filter(action="content_vertaling_toegepast")
        self.assertEqual(logs.count(), 3)
        log = logs.get(target_type="product")
        self.assertEqual(
            (log.tenant_id, log.actor_id, log.target_id),
            (self.tenant.pk, self.owner.pk, self.product.pk),
        )
        self.assertEqual(log.changes["language"], "en")
        self.assertEqual(log.changes["translation_version"], {"old": None, "new": 1})
        newer = self.item(self.option, "option", "name", "Cut", translation_version=2)
        self.assertEqual(self.run_import([newer]).updated, 1)
        self.assertEqual(ProductOptionTranslation.objects.get().text, "Cut")

    def test_older_or_conflicting_version_is_refused(self) -> None:
        self.run_import(
            [self.item(self.category, "category", "name", "Bread", translation_version=2)]
        )
        for changes, code in (
            ({"translation_version": 1}, "older_version"),
            ({"translation_version": 2, "text": "Breads"}, "version_conflict"),
        ):
            values: dict[str, Any] = {"text": "Bread", **changes}
            with self.subTest(code=code), self.assertRaises(TranslationImportError) as caught:
                self.run_import([self.item(self.category, "category", "name", **values)])
            self.assertEqual(caught.exception.code, code)

    def test_foreign_tenant_or_xss_rolls_back_the_whole_request(self) -> None:
        bad_items = (
            ("unknown_object", self.item(self.other_product, "product", "description", "Spelt.")),
            (
                "unsafe_markup",
                self.item(self.product, "product", "short_description", "<img src=x onerror=1>"),
            ),
            # Productnaam is een eigennaam (COMMIT_42C002): nooit een vertaling.
            (
                "unknown_field",
                TranslationImportItem(
                    "product", self.product.pk, "name", "en", "0" * 64, 1, "Seed bread"
                ),
            ),
            (
                "unknown_kind",
                TranslationImportItem(
                    "auth.User", self.owner.pk, "username", "en", "0" * 64, 1, "x"
                ),
            ),
        )
        for code, bad in bad_items:
            with self.subTest(code=code), self.assertRaises(TranslationImportError) as caught:
                self.run_import([*self.items(), bad])
            self.assertEqual(caught.exception.code, code)
            self.assertEqual(caught.exception.index, 3)
        self.assertEqual(self.stored(), 0)

    def test_concurrent_source_edit_rolls_back_everything(self) -> None:
        real = kern._validate
        calls = {"n": 0}

        def edit_between_check_and_lock(*args: Any, **kwargs: Any) -> Any:
            calls["n"] += 1
            if calls["n"] == 2:
                Product.objects.filter(pk=self.product.pk).update(description="Nu met walnoten.")
            return real(*args, **kwargs)

        with patch.object(kern, "_validate", side_effect=edit_between_check_and_lock):
            with self.assertRaises(TranslationImportError) as caught:
                self.run_import(self.items())
        self.assertEqual(caught.exception.code, "stale_source")
        self.assertEqual(self.stored(), 0)

    def test_no_price_stock_or_source_updates(self) -> None:
        product_before = Product.objects.filter(pk=self.product.pk).values().get()
        prices_before = list(ProductPrice.objects.values_list("price", flat=True))
        option_before = ProductOption.objects.filter(pk=self.option.pk).values().get()
        self.run_import(self.items())
        self.assertEqual(Product.objects.filter(pk=self.product.pk).values().get(), product_before)
        self.assertEqual(list(ProductPrice.objects.values_list("price", flat=True)), prices_before)
        self.assertEqual(
            ProductOption.objects.filter(pk=self.option.pk).values().get(), option_before
        )

    def test_duplicate_item_is_refused(self) -> None:
        first = self.items()[0]
        with self.assertRaises(TranslationImportError) as caught:
            self.run_import([first, first])
        self.assertEqual(caught.exception.code, "duplicate_item")


@skipUnless(connection.vendor == "postgresql", "rijlocks vereisen PostgreSQL")
class ProductTranslationImportLockTests(TransactionTestCase):
    """Tijdens de import houdt de transactie de bronrij vast: een bronedit moet wachten."""

    def test_source_row_is_locked_while_writing(self) -> None:
        delete_all_tenants()
        tenant = Tenant.objects.create(name="Lock", slug="lock", domain="lock.nl")
        actor = User.objects.create_superuser("lockadmin", password="x-wachtwoord-1")  # noqa: S106
        product = Product.objects.create(tenant=tenant, name="Desem", description="Desem.")
        item = TranslationImportItem(
            "product",
            product.pk,
            "description",
            "en",
            object_source_hash(product, "product", "description"),
            1,
            "Sourdough.",
        )
        locked, release, outcome = threading.Event(), threading.Event(), {}
        real_write = kern._write

        def hold_lock(*args: Any, **kwargs: Any) -> None:
            locked.set()
            release.wait(10)
            real_write(*args, **kwargs)

        def run() -> None:
            try:
                with patch.object(kern, "_write", side_effect=hold_lock):
                    import_product_translations(
                        tenant=tenant, actor=actor, items=[item], dry_run=False
                    )
                outcome["ok"] = True
            finally:
                connection.close()

        worker = threading.Thread(target=run)
        worker.start()
        self.assertTrue(locked.wait(10))
        try:
            with self.assertRaises(OperationalError), transaction.atomic():
                Product.objects.select_for_update(nowait=True).get(pk=product.pk)
        finally:
            release.set()
            worker.join(10)
        self.assertTrue(outcome.get("ok"))
        self.assertEqual(ProductTranslation.objects.get().text, "Sourdough.")
