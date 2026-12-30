"""Paletkeuze wijzigt uitsluitend de huisstijl van de opgegeven tenant."""

from __future__ import annotations

import json
from datetime import timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from branding.models import BrandKit
from branding.services.colors import contrast_ratio
from branding.services.fonts import get_font_family
from core.test_base import TwoTenantTestCase


class LoadBrandKitTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.first = BrandKit.load(self.tenant)
        self.target = BrandKit.load(self.other_tenant)
        self.target.app_title = "Eigen testtitel"
        self.target.packbon_footer_text = "Eigen testvoettekst"
        self.target.font_preset = "classic"
        self.target.save()
        self.palette = json.loads(
            (Path(settings.BASE_DIR) / "fixtures/brandkit-neutral.json").read_text()
        )

    def _load(self, palette: str = "neutral") -> None:
        call_command("load_brandkit", palette, tenant_id=self.other_tenant.pk, stdout=StringIO())

    def test_all_palettes_preserve_other_tenant_and_non_palette_fields(self) -> None:
        first = BrandKit.objects.for_tenant(self.tenant).values().get()
        for palette in ("warm", "neutral", "cool"):
            with self.subTest(palette=palette):
                before = BrandKit.objects.for_tenant(self.other_tenant).values().get()
                self._load(palette)
                after = BrandKit.objects.for_tenant(self.other_tenant).values().get()
                for name, value in before.items():
                    if not name.startswith(("color_", "font_family")) and name not in (
                        "font_preset",
                        "updated_at",
                    ):
                        self.assertEqual(after[name], value, name)
                self.assertEqual(after["font_preset"], "")
                expected = json.loads(
                    (Path(settings.BASE_DIR) / f"fixtures/brandkit-{palette}.json").read_text()
                )[0]["fields"]
                self.assertEqual(after["color_accent"], expected["color_accent"])
                self.assertEqual(get_font_family(self.other_tenant), expected["font_family"])
                self.assertGreaterEqual(
                    contrast_ratio(after["color_text_accent"], after["color_background"]), 4.5
                )
                self.assertEqual(BrandKit.objects.for_tenant(self.tenant).values().get(), first)

    def test_missing_or_unknown_tenant_and_invalid_palette_are_rejected(self) -> None:
        before = list(BrandKit.objects.order_by("pk").values())
        for args, kwargs in (
            (("warm",), {}),
            (("warm",), {"tenant_id": 999999}),
            (("unknown",), {"tenant_id": self.other_tenant.pk}),
        ):
            with self.subTest(args=args, kwargs=kwargs), self.assertRaises(CommandError):
                call_command("load_brandkit", *args, **kwargs)
        self.assertEqual(list(BrandKit.objects.order_by("pk").values()), before)

    def test_cache_is_tenant_scoped_and_stale_cache_cannot_overwrite_fresh_data(self) -> None:
        BrandKit.load(self.other_tenant)
        other_cache = cache.get(f"brandkit:{self.tenant.pk}")
        BrandKit.objects.for_tenant(self.other_tenant).update(app_title="Vers uit de database")
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            self._load()
            self.assertIsNone(cache.get(f"brandkit:{self.other_tenant.pk}"))
            # Een lezer tijdens de transactie mag na commit geen oud cache-item achterlaten.
            cache.set(f"brandkit:{self.other_tenant.pk}", self.target)
        self.assertEqual(len(callbacks), 1)
        self.assertIsNone(cache.get(f"brandkit:{self.other_tenant.pk}"))
        self.assertEqual(cache.get(f"brandkit:{self.tenant.pk}"), other_cache)
        self.assertEqual(BrandKit.load(self.other_tenant).app_title, "Vers uit de database")

    def test_new_kit_is_created_only_for_the_selected_tenant_and_can_be_reloaded(self) -> None:
        BrandKit.objects.for_tenant(self.other_tenant).delete()
        self._load()
        created = BrandKit.objects.for_tenant(self.other_tenant).get()
        self._load()
        self.assertEqual(BrandKit.objects.for_tenant(self.other_tenant).get().pk, created.pk)
        self.assertEqual(BrandKit.objects.for_tenant(self.tenant).get().pk, self.first.pk)

    def test_existing_media_are_not_opened_or_overwritten(self) -> None:
        BrandKit.objects.for_tenant(self.other_tenant).update(
            logo="synthetic/existing.png",
            hero_image="synthetic/hero.png",
            packbon_logo="synthetic/print.png",
            welcome_image="synthetic/welcome.png",
        )
        with (
            patch("django.core.files.storage.default_storage.open", side_effect=AssertionError),
            patch("django.core.files.storage.default_storage.save", side_effect=AssertionError),
            patch("django.core.files.storage.default_storage.delete", side_effect=AssertionError),
        ):
            self._load()
        self.target.refresh_from_db()
        self.assertEqual(self.target.logo.name, "synthetic/existing.png")
        self.assertEqual(self.target.hero_image.name, "synthetic/hero.png")
        self.assertEqual(self.target.packbon_logo.name, "synthetic/print.png")
        self.assertEqual(self.target.welcome_image.name, "synthetic/welcome.png")

    def test_fixture_identity_and_non_palette_values_are_ignored(self) -> None:
        self.palette[0]["pk"] = self.first.pk
        self.palette[0]["fields"].update(tenant=self.tenant.pk, app_title="Niet overnemen")
        with TemporaryDirectory() as directory, override_settings(BASE_DIR=Path(directory)):
            fixtures = Path(directory) / "fixtures"
            fixtures.mkdir()
            (fixtures / "brandkit-neutral.json").write_text(json.dumps(self.palette))
            self._load()
        self.target.refresh_from_db()
        self.assertEqual(self.target.tenant_id, self.other_tenant.pk)
        self.assertEqual(self.target.app_title, "Eigen testtitel")

    def test_invalid_fixtures_leave_no_partially_created_kit(self) -> None:
        BrandKit.objects.for_tenant(self.other_tenant).delete()
        invalid = ["not-json", "[]", "{}", '[{"model":"core.tenant","fields":{}}]']
        for field, value in (
            ("color_accent", "bad-color"),
            ("color_accent", 42),
            ("font_family", "serif; color:red"),
            ("font_family", None),
        ):
            payload = json.loads(json.dumps(self.palette))
            payload[0]["fields"][field] = value
            invalid.append(json.dumps(payload))
        missing = json.loads(json.dumps(self.palette))
        del missing[0]["fields"]["color_accent"]
        invalid.append(json.dumps(missing))
        with TemporaryDirectory() as directory, override_settings(BASE_DIR=Path(directory)):
            fixtures = Path(directory) / "fixtures"
            fixtures.mkdir()
            for content in invalid:
                with self.subTest(content=content):
                    (fixtures / "brandkit-neutral.json").write_text(content)
                    with self.assertRaises(CommandError):
                        self._load()
                    self.assertFalse(BrandKit.objects.for_tenant(self.other_tenant).exists())

    def test_missing_fixture_preserves_existing_kit(self) -> None:
        before = BrandKit.objects.for_tenant(self.other_tenant).values().get()
        with TemporaryDirectory() as directory, override_settings(BASE_DIR=Path(directory)):
            with self.assertRaises(CommandError):
                self._load()
        self.assertEqual(BrandKit.objects.for_tenant(self.other_tenant).values().get(), before)

    def test_palette_updates_cache_timestamp_but_keeps_creation_time(self) -> None:
        created_at = self.target.created_at
        next_time = self.target.updated_at + timedelta(seconds=1)
        with patch("django.utils.timezone.now", return_value=next_time):
            self._load()
        self.target.refresh_from_db()
        self.assertEqual(self.target.updated_at, next_time)
        self.assertEqual(self.target.created_at, created_at)
