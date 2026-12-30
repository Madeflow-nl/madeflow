"""Gecontroleerde brandingcopy toepassen (COMMIT_39)."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User

from branding.models import BrandKit, BrandKitTranslation
from branding.services.translation_import import import_branding_translations
from core.services import translation_import as kern
from core.services.translation_import import TranslationImportError, TranslationImportItem
from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash


class BrandingTranslationImportTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = User.objects.create_superuser(
            "platform", password="x-wachtwoord-1"
        )  # noqa: S106
        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.about_text = "<p>Sinds 1998 met desem.</p>"
        self.brandkit.save()
        self.other = BrandKit.load(self.other_tenant)

    def item(self, source: Any, veld: str, text: str) -> TranslationImportItem:
        return TranslationImportItem(
            "brandkit", source.pk, veld, "fr", object_source_hash(source, "brandkit", veld), 1, text
        )

    def items(self) -> list[TranslationImportItem]:
        return [
            self.item(self.brandkit, "tagline", "Boulangerie artisanale"),
            self.item(self.brandkit, "about_text", "<p>Depuis 1998 au levain.</p>"),
        ]

    def run_import(self, items: list[TranslationImportItem], dry_run: bool = False) -> Any:
        return import_branding_translations(
            tenant=self.tenant, actor=self.admin, items=items, dry_run=dry_run
        )

    def test_dry_run_then_import_keeps_dutch_defaults(self) -> None:
        tagline = self.brandkit.tagline
        self.assertEqual(self.run_import(self.items(), dry_run=True).created, 2)
        self.assertFalse(BrandKitTranslation.objects.exists())
        self.assertEqual(self.run_import(self.items()).created, 2)
        self.brandkit.refresh_from_db()
        self.assertEqual(self.brandkit.tagline, tagline)
        self.assertEqual(self.run_import(self.items()).unchanged, 2)

    def test_other_tenant_brandkit_and_unsafe_html_roll_back(self) -> None:
        for code, bad in (
            ("unknown_object", self.item(self.other, "tagline", "Ailleurs")),
            ("unsafe_markup", self.item(self.brandkit, "about_heading", "<b>Nous</b>")),
        ):
            with self.subTest(code=code), self.assertRaises(TranslationImportError) as caught:
                self.run_import([*self.items(), bad])
            self.assertEqual(caught.exception.code, code)
        self.assertFalse(BrandKitTranslation.objects.exists())

    def test_source_edit_during_import_rolls_back(self) -> None:
        real, calls = kern._validate, {"n": 0}

        def edit(*args: Any, **kwargs: Any) -> Any:
            calls["n"] += 1
            if calls["n"] == 2:
                BrandKit.objects.filter(pk=self.brandkit.pk).update(tagline="Nieuw")
            return real(*args, **kwargs)

        with patch.object(kern, "_validate", side_effect=edit):
            with self.assertRaises(TranslationImportError) as caught:
                self.run_import(self.items())
        self.assertEqual(caught.exception.code, "stale_source")
        self.assertFalse(BrandKitTranslation.objects.exists())
