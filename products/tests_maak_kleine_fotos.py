"""Tests voor ``manage.py maak_kleine_fotos`` (docs/features/snelle-productfotos.md)."""

from __future__ import annotations

from io import StringIO

from django.core.files.storage import default_storage
from django.core.management import CommandError, call_command

from core.models import Tenant
from products.models.product import Product
from products.services import thumbnails
from products.tests_services_thumbnails import ThumbnailTestCase, _photo


class MaakKleineFotosTest(ThumbnailTestCase):
    """Bestaande foto's zonder kleine versie (zoals van voor deze feature)."""

    def setUp(self) -> None:
        super().setUp()
        self.product = self._product_with_image()
        self.small = thumbnails.thumbnail_name(self.product.image.name)
        default_storage.delete(self.small)
        self.other_tenant = Tenant.objects.create(name="Andere bakker", slug="andere-bakker")
        self.other = Product.objects.create(name="Taart", tenant=self.other_tenant)
        self.other.image = _photo("taart.jpg")
        self.other.save()
        self.other_small = thumbnails.thumbnail_name(self.other.image.name)
        default_storage.delete(self.other_small)

    def _run(self, *args: str) -> str:
        out = StringIO()
        call_command("maak_kleine_fotos", *args, stdout=out, stderr=StringIO())
        return out.getvalue()

    def test_creates_missing_thumbnails(self) -> None:
        output = self._run()
        self.assertTrue(default_storage.exists(self.small))
        self.assertTrue(default_storage.exists(self.other_small))
        self.assertIn("Gemaakt: 2", output)

    def test_is_idempotent(self) -> None:
        self._run()
        mtime = default_storage.get_modified_time(self.small)
        output = self._run()
        self.assertIn("Gemaakt: 0, al actueel: 2", output)
        self.assertEqual(default_storage.get_modified_time(self.small), mtime)

    def test_dry_run_writes_nothing(self) -> None:
        output = self._run("--dry-run")
        self.assertFalse(default_storage.exists(self.small))
        self.assertIn("Te maken: 2", output)

    def test_only_given_tenant(self) -> None:
        self._run("--tenant", str(self.tenant.pk))
        self.assertTrue(default_storage.exists(self.small))
        self.assertFalse(default_storage.exists(self.other_small))

    def test_unknown_tenant_fails(self) -> None:
        with self.assertRaises(CommandError):
            self._run("--tenant", "999999")

    def test_force_rewrites_existing(self) -> None:
        self._run()
        output = self._run("--force")
        self.assertIn("Gemaakt: 2", output)

    def test_missing_file_is_counted_not_fatal(self) -> None:
        default_storage.delete(self.product.image.name)
        output = self._run()
        self.assertIn("bestand ontbreekt: 1", output)
        self.assertTrue(default_storage.exists(self.other_small))
