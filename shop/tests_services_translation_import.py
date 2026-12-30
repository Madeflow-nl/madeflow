"""Gecontroleerde FAQ, winkelteksten en openingstijden toepassen (COMMIT_38)."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction

from core.services import translation_import as kern
from core.services.translation_import import TranslationImportError, TranslationImportItem
from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash
from orders.models import PickupLocation, PickupLocationTranslation
from shop.models import FaqItem, FaqItemTranslation, TenantTextTranslation
from shop.services.translation_import import import_shop_translations
from shop.translation_models import missing_shop_translations


class ShopTranslationImportTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = User.objects.create_superuser(
            "platform", password="x-wachtwoord-1"
        )  # noqa: S106
        FaqItem.objects.for_tenant(self.tenant).delete()
        self.tenant.legal_terms_content = "Bestellen tot 2 dagen vooraf. Bevat gluten en noten."
        self.tenant.vacation_message = "Gesloten tot 12 augustus."
        self.tenant.save(update_fields=["legal_terms_content", "vacation_message"])
        self.faq = FaqItem.objects.create(
            tenant=self.tenant, question="Kan ik afhalen?", answer="<p>Ja, op zaterdag.</p>"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True, opening_hours="Wo+Vr 8-17, Za 8-14"
        )
        self.other_location = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Elders", opening_hours="Ma 9-12"
        )

    def item(
        self, source: Any, kind: str, veld: str, text: str, **changes: Any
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

    def complete_en(self) -> list[TranslationImportItem]:
        texts = {
            ("tenant", "legal_terms_title"): "Terms and conditions",
            (
                "tenant",
                "legal_terms_content",
            ): "Order up to 2 days ahead. Contains gluten and nuts.",
            ("tenant", "legal_privacy_title"): "Privacy statement",
            ("tenant", "legal_cookies_title"): "Cookie policy",
            ("tenant", "vacation_message"): "Closed until 12 August.",
            ("faq", "question"): "Can I collect?",
            ("faq", "answer"): "<p>Yes, on Saturday.</p>",
            ("pickup_location", "opening_hours"): "Wed+Fri 8-17, Sat 8-14",
        }
        sources = {"tenant": self.tenant, "faq": self.faq, "pickup_location": self.location}
        return [self.item(sources[kind], kind, veld, text) for (kind, veld), text in texts.items()]

    def run_import(self, items: list[TranslationImportItem], dry_run: bool = False) -> Any:
        return import_shop_translations(
            tenant=self.tenant, actor=self.admin, items=items, dry_run=dry_run
        )

    def stored(self) -> int:
        return (
            FaqItemTranslation.objects.count()
            + TenantTextTranslation.objects.count()
            + PickupLocationTranslation.objects.count()
        )

    def test_complete_import_clears_the_release_block(self) -> None:
        missing = missing_shop_translations(self.tenant, "en")
        self.assertIn(("pickup_location", "opening_hours", self.location.pk), missing)
        self.assertEqual(self.run_import(self.complete_en(), dry_run=True).created, 8)
        self.assertEqual(self.stored(), 0)
        self.assertEqual(self.run_import(self.complete_en()).created, 8)
        self.assertEqual(missing_shop_translations(self.tenant, "en"), [])

    def test_terms_and_allergens_are_never_lost(self) -> None:
        before = self.tenant.legal_terms_content
        dropped = self.item(
            self.tenant, "tenant", "legal_terms_content", "Order up to 2 days ahead."
        )
        with self.assertRaises(TranslationImportError):
            self.run_import([dropped, self.item(self.faq, "faq", "question", "")])
        self.run_import(self.complete_en())
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.legal_terms_content, before)
        stored = TenantTextTranslation.objects.get(field="legal_terms_content").text
        self.assertIn("gluten and nuts", stored)

    def test_changed_essential_instruction_blocks_readiness_again(self) -> None:
        self.run_import(self.complete_en())
        PickupLocation.objects.filter(pk=self.location.pk).update(opening_hours="Za 8-12")
        self.assertEqual(
            missing_shop_translations(self.tenant, "en"),
            [("pickup_location", "opening_hours", self.location.pk)],
        )
        with self.assertRaises(TranslationImportError) as caught:
            self.run_import(self.complete_en()[-1:])
        self.assertEqual(caught.exception.code, "stale_source")

    def test_numbers_unsafe_html_and_foreign_sources_roll_back(self) -> None:
        cases = (
            (
                "number_mismatch",
                self.item(self.location, "pickup_location", "opening_hours", "Wed 9-17"),
            ),
            ("unsafe_markup", self.item(self.faq, "faq", "answer", '<p onclick="x()">Yes</p>')),
            (
                "unknown_object",
                self.item(self.other_location, "pickup_location", "opening_hours", "Mon 9-12"),
            ),
            (
                "unknown_object",
                TranslationImportItem(
                    "tenant",
                    self.other_tenant.pk,
                    "vacation_message",
                    "en",
                    object_source_hash(self.other_tenant, "tenant", "vacation_message"),
                    1,
                    "x",
                ),
            ),
        )
        for code, bad in cases:
            with self.subTest(code=code), self.assertRaises(TranslationImportError) as caught:
                # Alleen de vijf tenantteksten erbij: de slechte regel is geen dubbel item.
                self.run_import([*self.complete_en()[:5], bad])
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.stored(), 0)

    def test_source_edit_during_import_rolls_back(self) -> None:
        real, calls = kern._validate, {"n": 0}

        def edit(*args: Any, **kwargs: Any) -> Any:
            calls["n"] += 1
            if calls["n"] == 2:
                FaqItem.objects.filter(pk=self.faq.pk).update(question="Kan ik bezorgen?")
            return real(*args, **kwargs)

        with patch.object(kern, "_validate", side_effect=edit):
            with self.assertRaises(TranslationImportError) as caught:
                self.run_import(self.complete_en())
        self.assertEqual(caught.exception.code, "stale_source")
        self.assertEqual(self.stored(), 0)

    def test_location_translation_model_guards_tenant_and_allowlist(self) -> None:
        values: dict[str, Any] = {
            "tenant": self.tenant,
            "location": self.other_location,
            "field": "opening_hours",
            "language": "de",
            "text": "Mo 9-12",
            "source_hash": "0" * 64,
            "translation_version": 1,
        }
        with self.assertRaises(ValueError):
            PickupLocationTranslation.objects.create(**values)
        values.update(location=self.location, field="name")
        with self.assertRaises(IntegrityError), transaction.atomic():
            PickupLocationTranslation.objects.create(**values)
