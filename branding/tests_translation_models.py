"""Vertaalde brandingcopy (COMMIT_35)."""

from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from branding.models import BrandKit, BrandKitTranslation
from core.test_base import TwoTenantTestCase
from core.translation_content import (
    ContentContractError,
    PreparedText,
    object_source_hash,
    validate_prepared_text,
)


class BrandKitTranslationTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.about_text = "<p>Wij bakken sinds 1998 met desem.</p>"
        self.brandkit.save()
        self.other_brandkit = BrandKit.load(self.other_tenant)

    def record(self, veld: str, **changes: Any) -> BrandKitTranslation:
        values: dict[str, Any] = {
            "tenant": self.tenant,
            "brandkit": self.brandkit,
            "field": veld,
            "language": "en",
            "text": "Translated",
            "source_hash": object_source_hash(self.brandkit, "brandkit", veld),
            "translation_version": 1,
        }
        values.update(changes)
        return BrandKitTranslation.objects.create(**values)

    def test_translation_belongs_to_own_brandkit_and_tenant(self) -> None:
        self.record("tagline", text="Artisan bakery")
        with self.assertRaises(ValueError):
            self.record("tagline", brandkit=self.other_brandkit, language="de")
        with self.assertRaises(ValueError):
            self.record("tagline", tenant=self.other_tenant, language="fr")
        self.assertEqual(self.brandkit.translations.get().text, "Artisan bakery")
        self.assertFalse(BrandKitTranslation.objects.for_tenant(self.other_tenant).exists())

    def test_names_and_colours_are_not_translatable(self) -> None:
        for veld in ("app_title", "bakker_naam", "color_accent", "legal_terms"):
            with self.subTest(veld=veld), self.assertRaises(ContentContractError):
                object_source_hash(self.brandkit, "brandkit", veld)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.record("tagline", field="app_title")

    def test_about_text_is_sanitized_html_and_keeps_the_year(self) -> None:
        base: dict[str, Any] = {
            "kind": "brandkit",
            "field": "about_text",
            "language": "de",
            "source_hash": object_source_hash(self.brandkit, "brandkit", "about_text"),
            "translation_version": 1,
        }
        ok = validate_prepared_text(
            PreparedText(**base, text="<p>Wir backen seit 1998 mit Sauerteig.</p>"),
            current_source=self.brandkit.about_text,
        )
        self.assertEqual(ok.text, "<p>Wir backen seit 1998 mit Sauerteig.</p>")
        for text in (
            '<p onmouseover="x()">Wir backen seit 1998.</p>',
            "<p>Wir backen seit 1999 mit Sauerteig.</p>",
        ):
            with self.subTest(text=text), self.assertRaises(ContentContractError):
                validate_prepared_text(
                    PreparedText(**base, text=text), current_source=self.brandkit.about_text
                )

    def test_unique_per_field_and_language(self) -> None:
        self.record("about_heading")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.record("about_heading", text="Again")
