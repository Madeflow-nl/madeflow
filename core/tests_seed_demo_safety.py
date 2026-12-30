"""Proefmodus bewaart echte rijen en opslagbytes, ook bij wisopties."""

from __future__ import annotations

from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from PIL import Image

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from customers.models import Customer
from products.models import Product


@override_settings(
    DEBUG=True,
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class SeedDemoSafetyTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        media = TemporaryDirectory(prefix="seed-safety-")
        self.addCleanup(media.cleanup)
        self.media = Path(media.name)
        self.enterContext(override_settings(MEDIA_ROOT=self.media))
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])
        self.product = self._product_with_images(self.tenant)
        self.other_product = self._product_with_images(self.other_tenant)

    def _product_with_images(self, tenant: Tenant) -> Product:
        product = Product.objects.create(tenant=tenant, name="Proefbrood", sku="BRD-PROEF")
        buffer = BytesIO()
        Image.new("RGB", (800, 800), "#abcdef").save(buffer, format="WEBP")
        product.image.save("voor.webp", ContentFile(buffer.getvalue()), save=False)
        product.image_secondary.save("achter.webp", ContentFile(buffer.getvalue()), save=False)
        product.save()
        return product

    def _files(self) -> dict[str, bytes]:
        return {
            str(path.relative_to(self.media)): path.read_bytes()
            for path in self.media.rglob("*")
            if path.is_file()
        }

    def _preview(self, **options: Any) -> str:
        products = list(Product.objects.order_by("pk").values())
        customers = list(Customer.objects.order_by("pk").values())
        tenants = list(Tenant.objects.order_by("pk").values())
        files = self._files()
        for product in (self.product, self.other_product):
            self.assertIn(product.image.name, files)
            self.assertIn(product.image_secondary.name, files)
        output = StringIO()
        with CaptureQueriesContext(connection) as queries:
            call_command(
                "seed_demo_data", tenant_id=self.tenant.pk, dry_run=True, stdout=output, **options
            )
        with self.subTest(resource="opslag"):
            self.assertEqual(self._files(), files)
        with self.subTest(resource="database"):
            self.assertEqual(list(Product.objects.order_by("pk").values()), products)
            self.assertEqual(list(Customer.objects.order_by("pk").values()), customers)
            self.assertEqual(list(Tenant.objects.order_by("pk").values()), tenants)
        with self.subTest(resource="SQL zonder mutaties"):
            writes = [
                query["sql"]
                for query in queries.captured_queries
                if query["sql"]
                .lstrip()
                .upper()
                .startswith(("INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER", "TRUNCATE"))
            ]
            self.assertEqual(writes, [])
        return output.getvalue()

    def test_dry_run_preserves_database_and_storage(self) -> None:
        self.assertIn("zou aanmaken", self._preview())

    def test_missing_tenant_choice_is_rejected_before_any_query(self) -> None:
        files = self._files()
        with self.assertNumQueries(0), self.assertRaisesMessage(CommandError, "--tenant-id"):
            call_command("seed_demo_data", force=True, dry_run=True, stdout=StringIO())
        self.assertEqual(self._files(), files)

    def test_each_profile_preview_preserves_database_and_storage(self) -> None:
        for profile in ("standaard", "krakeling"):
            with self.subTest(profile=profile):
                self.assertIn(f"profiel {profile}", self._preview(profile=profile))

    def test_clear_dry_run_preserves_database_and_storage(self) -> None:
        output = self._preview(clear=True)
        self.assertIn("zou wissen", output)
        self.assertIn("zou aanmaken", output)

    def test_clear_only_dry_run_preserves_database_and_storage(self) -> None:
        output = self._preview(clear=True, no_seed=True)
        self.assertIn("zou wissen", output)
        self.assertNotIn("zou aanmaken", output)

    @override_settings(DEBUG=False)
    def test_force_cannot_preview_or_clear_a_non_demo_tenant(self) -> None:
        files = self._files()
        with self.assertRaisesMessage(CommandError, "is_demo=False"):
            call_command(
                "seed_demo_data",
                tenant_id=self.other_tenant.pk,
                force=True,
                dry_run=True,
                clear=True,
                no_seed=True,
            )
        self.assertEqual(self._files(), files)
        self.assertTrue(Product.objects.filter(pk=self.other_product.pk).exists())

    def test_no_seed_requires_clear_even_in_preview(self) -> None:
        with self.assertRaisesMessage(CommandError, "--no-seed requires --clear"):
            call_command("seed_demo_data", tenant_id=self.tenant.pk, dry_run=True, no_seed=True)

    def test_preview_rejects_a_missing_tenant(self) -> None:
        with self.assertRaises(CommandError):
            call_command("seed_demo_data", tenant_id=999999, dry_run=True, clear=True)

    @override_settings(DEBUG=False)
    def test_preview_keeps_the_debug_guard(self) -> None:
        with self.assertRaisesMessage(CommandError, "DEBUG=True"):
            call_command("seed_demo_data", tenant_id=self.tenant.pk, dry_run=True)

    def test_real_clear_only_removes_selected_tenant_data_and_product_files(self) -> None:
        files = self._files()
        call_command(
            "seed_demo_data", tenant_id=self.tenant.pk, clear=True, no_seed=True, verbosity=0
        )
        self.assertFalse(Product.objects.filter(pk=self.product.pk).exists())
        self.assertFalse(Customer.objects.filter(pk=self.customer.pk).exists())
        self.assertTrue(Product.objects.filter(pk=self.other_product.pk).exists())
        self.assertTrue(Customer.objects.filter(pk=self.other_customer.pk).exists())
        after = self._files()
        self.assertNotIn(self.product.image.name, after)
        self.assertNotIn(self.product.image_secondary.name, after)
        for name in (self.other_product.image.name, self.other_product.image_secondary.name):
            self.assertEqual(after[name], files[name])
