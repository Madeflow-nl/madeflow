"""Beperkte dry-run/importingang voor voorbereide vertalingen (COMMIT_40)."""

from __future__ import annotations

import hashlib
import json
import tempfile
from io import StringIO
from pathlib import Path
from typing import Any

from django.contrib.auth.models import User
from django.core.management import CommandError, call_command

from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash
from pages.models import Page, PageTranslation
from products.models import Product, ProductTranslation

GEHEIM = "Sourdough loaf, secret recipe"


def decision_rows(output: str) -> list[str]:
    """De regels met soort, ID, veld, taal en besluit."""
    return [line for line in output.splitlines() if "->" in line]


class ImportTranslationsCommandTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        User.objects.create_superuser("platform", password="x-wachtwoord-1")  # noqa: S106
        self.product = Product.objects.create(
            tenant=self.tenant, name="Desem", description="Desembrood, geheim recept."
        )
        self.page = Page.objects.create(tenant=self.tenant, title="Over ons", slug="cmd-over")
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def row(self, source: Any, kind: str, veld: str, text: str, **changes: Any) -> dict[str, Any]:
        row = {
            "kind": kind,
            "object_id": source.pk,
            "field": veld,
            "language": "en",
            "source_hash": object_source_hash(source, kind, veld),
            "translation_version": 1,
            "text": text,
        }
        row.update(changes)
        return row

    def manifest(self, items: list[dict[str, Any]], tenant: str | None = None) -> tuple[str, str]:
        raw = json.dumps({"tenant": tenant or self.tenant.slug, "items": items}).encode()
        path = Path(self.folder.name) / "manifest.json"
        path.write_bytes(raw)
        return str(path), hashlib.sha256(raw).hexdigest()

    def call(self, path: str, *extra: str, actor: str = "platform") -> str:
        out = StringIO()
        call_command(
            "import_translations",
            "--tenant",
            self.tenant.slug,
            "--actor",
            actor,
            "--manifest",
            path,
            *extra,
            stdout=out,
        )
        return out.getvalue()

    def items(self) -> list[dict[str, Any]]:
        return [
            self.row(self.product, "product", "description", GEHEIM),
            self.row(self.page, "page", "title", "About us"),
        ]

    def test_dry_run_default_and_apply_report_the_same_rows(self) -> None:
        path, checksum = self.manifest(self.items())
        dry = self.call(path)
        self.assertIn(f"dry-run tenant={self.tenant.slug} checksum={checksum}", dry)
        self.assertFalse(ProductTranslation.objects.exists())
        applied = self.call(path, "--apply", "--checksum", checksum)
        self.assertEqual(decision_rows(dry), decision_rows(applied))
        self.assertEqual(len(decision_rows(dry)), 2)
        self.assertEqual(ProductTranslation.objects.get().text, GEHEIM)
        self.assertEqual(PageTranslation.objects.get().text, "About us")
        self.assertNotIn("secret", dry + applied)

    def test_apply_needs_the_checksum_of_this_exact_manifest(self) -> None:
        path, checksum = self.manifest(self.items())
        for extra in ((), ("--checksum", "0" * 64)):
            with self.subTest(extra=extra), self.assertRaises(CommandError):
                self.call(path, "--apply", *extra)
        self.assertFalse(ProductTranslation.objects.exists())

    def test_unknown_domain_field_or_tenant_fails_without_writes(self) -> None:
        unknown_kind = self.row(self.product, "product", "description", "x")
        unknown_kind["kind"] = "auth.User"
        unknown_field = self.row(self.product, "product", "description", "x")
        unknown_field["field"] = "price"
        # Productnaam is een eigennaam en nooit een vertaling (COMMIT_42C002).
        product_name = {**self.row(self.product, "product", "description", "x"), "field": "name"}
        for bad in (unknown_kind, unknown_field, product_name):
            path, checksum = self.manifest([*self.items(), bad])
            with self.subTest(bad=bad["kind"] + bad["field"]), self.assertRaises(CommandError):
                self.call(path, "--apply", "--checksum", checksum)
        path, checksum = self.manifest(self.items(), tenant=self.other_tenant.slug)
        with self.assertRaises(CommandError):
            self.call(path, "--apply", "--checksum", checksum)
        path, _ = self.manifest(self.items(), tenant="*")
        with self.assertRaises(CommandError):
            self.call(path)
        self.assertFalse(ProductTranslation.objects.exists())

    def test_strict_manifest_shape_and_actor(self) -> None:
        extra_key = {**self.row(self.page, "page", "title", "x"), "model": "auth.User"}
        wrong_type = {**self.row(self.page, "page", "title", "x"), "object_id": "1"}
        for items in ([extra_key], [wrong_type], []):
            path, _ = self.manifest(items)
            with self.subTest(items=items), self.assertRaises(CommandError):
                self.call(path)
        path, checksum = self.manifest(self.items())
        with self.assertRaises(CommandError) as caught:
            self.call(path, "--apply", "--checksum", checksum, actor="bestaat-niet")
        self.assertIn("actor_not_allowed", str(caught.exception))
        self.assertNotIn("secret", str(caught.exception))
        self.assertFalse(ProductTranslation.objects.exists())
