"""De synthetische demo-route heeft geen beeldfixtures of fonts nodig."""

from __future__ import annotations

from datetime import date
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

from django.core.management import call_command
from django.db.models.fields.files import FieldFile
from django.test import override_settings
from PIL import Image

from branding.models import BrandKit, ShowcaseCard
from core.management.commands._seed_demo_images import synthetic_image
from core.management.commands.seed_demo_data import Command
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from products.models import Product
from products.services.thumbnails import thumbnail_name

_MODULE = "core.management.commands.seed_demo_data"


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class SeedSyntheticImagesTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        media = TemporaryDirectory(prefix="seed-images-")
        self.addCleanup(media.cleanup)
        self.media = Path(media.name)
        self.enterContext(override_settings(MEDIA_ROOT=self.media))
        frozen_date = self.enterContext(patch(f"{_MODULE}.date", wraps=date))
        frozen_date.today.return_value = self.FIXED_NOW.date()
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])
        self.command = Command(stdout=StringIO())
        self.command._verbosity = 0

    def _seed(self, **options: Any) -> None:
        with (
            patch(f"{_MODULE}.SEED_IMAGES_DIR") as fixtures,
            patch("PIL.ImageFont.truetype", side_effect=AssertionError("Geen fontbron nodig")),
        ):
            fixtures.__truediv__.side_effect = AssertionError("Geen beeldfixture nodig")
            call_command(
                "seed_demo_data",
                tenant_id=self.tenant.pk,
                force=True,
                synthetic_images=True,
                verbosity=0,
                **options,
            )

    def _assert_image(self, field: FieldFile) -> None:
        self.assertTrue(field)
        assert field.name is not None
        self.assertTrue(field.name.startswith(f"tenants/{self.tenant.pk}/"))
        with field.open("rb") as stream, Image.open(stream) as image:
            image.verify()

    def _files(self) -> dict[str, bytes]:
        return {
            str(path.relative_to(self.media)): path.read_bytes()
            for path in self.media.rglob("*")
            if path.is_file()
        }

    def test_full_command_generates_every_image_route_without_fixture_or_font_access(self) -> None:
        BrandKit.load(self.other_tenant)
        other = BrandKit.objects.for_tenant(self.other_tenant).values().get()
        self._seed(profile="krakeling")
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.name, "Bakkerij De Krakeling")
        self.assertEqual(BrandKit.objects.for_tenant(self.tenant).get().app_title, "De Krakeling")
        products = Product.objects.filter(tenant=self.tenant, parent__isnull=True)
        self.assertEqual(products.count(), 49)
        for product in products:
            self._assert_image(product.image)
            small = thumbnail_name(product.image.name)
            self.assertTrue(product.image.storage.exists(small))
            with product.image.storage.open(small) as stream, Image.open(stream) as image:
                self.assertEqual(image.size, (360, 360))
                image.verify()
        kit = BrandKit.objects.for_tenant(self.tenant).get()
        for field in (kit.hero_image, kit.logo, kit.favicon, kit.apple_touch_icon):
            self._assert_image(field)
        cards = ShowcaseCard.objects.filter(tenant=self.tenant)
        self.assertEqual(cards.count(), 4)
        for card in cards:
            self._assert_image(card.image)
        self.assertEqual(BrandKit.objects.for_tenant(self.other_tenant).values().get(), other)
        self.assertFalse(Product.objects.filter(tenant=self.other_tenant).exists())
        self.assertFalse(ShowcaseCard.objects.filter(tenant=self.other_tenant).exists())
        files = self._files()
        self._seed(profile="krakeling")
        self.assertEqual(self._files(), files)
        self.assertEqual(products.count(), 49)
        self.assertEqual(cards.count(), 4)

    def test_skip_images_still_skips_only_products(self) -> None:
        self._seed(skip_images=True)
        self.assertFalse(
            Product.objects.filter(tenant=self.tenant)
            .exclude(image="")
            .exclude(image=None)
            .exists()
        )
        kit = BrandKit.objects.for_tenant(self.tenant).get()
        self._assert_image(kit.hero_image)
        self._assert_image(kit.logo)
        cards = ShowcaseCard.objects.filter(tenant=self.tenant)
        self.assertEqual(cards.count(), 4)
        for card in cards:
            self._assert_image(card.image)

    def test_synthetic_preview_never_reads_fixtures_or_writes_media(self) -> None:
        for options in ({}, {"clear": True}, {"clear": True, "no_seed": True}):
            with self.subTest(options=options):
                self._seed(dry_run=True, **options)
                self.assertEqual(self._files(), {})

    def test_existing_branding_images_are_preserved(self) -> None:
        kit = BrandKit.load(self.tenant)
        kit.logo.save("existing.webp", synthetic_image("existing-logo", (512, 512)), save=False)
        kit.hero_image.save(
            "existing.webp", synthetic_image("existing-hero", (1200, 600)), save=False
        )
        kit.save()
        before = self._files()
        image_names = (kit.logo.name, kit.hero_image.name)
        self.command._seed_brandkit(self.tenant, synthetic_images=True)
        kit.refresh_from_db()
        self.assertEqual((kit.logo.name, kit.hero_image.name), image_names)
        self.assertEqual(self._files(), before)

    def test_default_route_still_reads_locally_created_fixtures(self) -> None:
        with TemporaryDirectory() as directory:
            fixtures = Path(directory)
            branding = fixtures / "branding"
            branding.mkdir()
            for path in [fixtures / "test.jpg", branding / "hero.jpg", branding / "logo.png"] + [
                branding / f"showcase-{number}.jpg" for number in range(1, 5)
            ]:
                Image.new("RGB", (800, 800), "#112233").save(path)
            product = Product.objects.create(tenant=self.tenant, name="Testbrood", sku="BRD-TEST")
            with (
                patch(f"{_MODULE}.SEED_IMAGES_DIR", fixtures),
                patch(f"{_MODULE}._PROFILES", {"standaard": {"logo_fixture": "logo.png"}}),
                patch(f"{_MODULE}.synthetic_image", side_effect=AssertionError("Opt-in vereist")),
                patch.object(Command, "_generate_placeholder", side_effect=AssertionError),
                patch.object(Command, "_placeholder_image", side_effect=AssertionError),
                patch.object(Command, "_generate_logo", side_effect=AssertionError),
            ):
                self.command._copy_seed_image("test", product)
                self.command._seed_brandkit(self.tenant)
                self.command._seed_showcase_cards(self.tenant)
            kit = BrandKit.objects.for_tenant(self.tenant).get()
            for field in (product.image, kit.hero_image, kit.logo):
                self._assert_image(field)
                with field.open("rb") as stream, Image.open(stream) as image:
                    pixel = image.convert("RGB").getpixel((image.width // 2, image.height // 2))
                    assert isinstance(pixel, tuple)
                    self.assertTrue(
                        all(abs(a - b) <= 3 for a, b in zip(pixel, (17, 34, 51), strict=False))
                    )
            self.assertEqual(ShowcaseCard.objects.filter(tenant=self.tenant).count(), 4)

    def test_generation_failure_is_visible(self) -> None:
        product = Product.objects.create(tenant=self.tenant, name="Testbrood", sku="BRD-TEST")
        with patch(f"{_MODULE}.synthetic_image", side_effect=OSError("testgeneratiefout")):
            with self.assertRaisesMessage(OSError, "testgeneratiefout"):
                self.command._copy_seed_image("unused", product, synthetic_images=True)
        product.refresh_from_db()
        self.assertFalse(product.image)
