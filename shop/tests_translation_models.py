"""Vertaalde FAQ en vaste winkelteksten (COMMIT_34)."""

from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from core.test_base import TwoTenantTestCase
from core.translation_content import ContentContractError, object_source_hash
from shop.models import FaqItem, FaqItemTranslation, TenantTextTranslation
from shop.translation_models import missing_shop_translations


class ShopTranslationModelTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.legal_terms_content = "Bestellen kan tot 2 dagen vooraf."
        self.tenant.vacation_message = "Gesloten tot 12 augustus."
        self.tenant.save(update_fields=["legal_terms_content", "vacation_message"])
        # Nieuwe tenants krijgen standaardvragen; deze test werkt met één eigen vraag.
        FaqItem.objects.for_tenant(self.tenant).delete()
        self.faq = FaqItem.objects.create(
            tenant=self.tenant, question="Kan ik afhalen?", answer="<p>Ja, op zaterdag.</p>"
        )
        self.other_faq = FaqItem.objects.create(
            tenant=self.other_tenant, question="Elders?", answer="<p>Nee.</p>"
        )

    def tenant_text(self, veld: str, **changes: Any) -> TenantTextTranslation:
        values: dict[str, Any] = {
            "tenant": self.tenant,
            "field": veld,
            "language": "en",
            "text": "Translated",
            "source_hash": object_source_hash(self.tenant, "tenant", veld),
            "translation_version": 1,
        }
        values.update(changes)
        return TenantTextTranslation.objects.create(**values)

    def faq_text(self, veld: str, **changes: Any) -> FaqItemTranslation:
        values: dict[str, Any] = {
            "tenant": self.tenant,
            "faq_item": self.faq,
            "field": veld,
            "language": "en",
            "text": "Translated",
            "source_hash": object_source_hash(self.faq, "faq", veld),
            "translation_version": 1,
        }
        values.update(changes)
        return FaqItemTranslation.objects.create(**values)

    def test_no_cross_tenant_source(self) -> None:
        with self.assertRaises(ValueError):
            self.faq_text("question", faq_item=self.other_faq)
        with self.assertRaises(ValueError):
            self.faq_text("question", tenant=self.other_tenant)
        self.tenant_text("vacation_message")
        self.assertFalse(TenantTextTranslation.objects.for_tenant(self.other_tenant).exists())
        self.assertFalse(FaqItemTranslation.objects.exists())

    def test_database_enforces_unique_language_and_allowlist(self) -> None:
        self.tenant_text("legal_terms_content")
        self.faq_text("answer", text="<p>Yes, on Saturday.</p>")
        for create, field, changes in (
            (self.tenant_text, "legal_terms_content", {}),
            (self.tenant_text, "legal_terms_content", {"field": "mailgun_domain"}),
            (self.faq_text, "answer", {}),
            (self.faq_text, "question", {"language": "nl"}),
        ):
            with self.subTest(field=field, changes=changes):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    create(field, **changes)
        with self.assertRaises(ContentContractError):
            object_source_hash(self.tenant, "tenant", "afzender_naam")

    def test_missing_required_text_blocks_release_until_translated(self) -> None:
        missing = missing_shop_translations(self.tenant, "en")
        # Titels hebben een NL-standaard en tellen dus mee; lege velden niet.
        self.assertEqual(
            missing,
            [
                ("tenant", "legal_terms_title", self.tenant.pk),
                ("tenant", "legal_terms_content", self.tenant.pk),
                ("tenant", "legal_privacy_title", self.tenant.pk),
                ("tenant", "legal_cookies_title", self.tenant.pk),
                ("tenant", "vacation_message", self.tenant.pk),
                ("faq", "question", self.faq.pk),
                ("faq", "answer", self.faq.pk),
            ],
        )
        self.assertIn(("tenant", "vacation_message", self.tenant.pk), missing)
        self.assertIn(("faq", "answer", self.faq.pk), missing)
        self.assertNotIn(("tenant", "delivery_day_text", self.tenant.pk), missing)
        for kind, field, _ in missing:
            (self.tenant_text if kind == "tenant" else self.faq_text)(field)
        self.assertEqual(missing_shop_translations(self.tenant, "en"), [])
        self.assertTrue(missing_shop_translations(self.tenant, "de"))

    def test_changed_source_makes_translation_missing_again_and_keeps_dutch(self) -> None:
        for kind, field, _ in missing_shop_translations(self.tenant, "fr"):
            (self.tenant_text if kind == "tenant" else self.faq_text)(field, language="fr")
        self.tenant.vacation_message = "Gesloten tot 19 augustus."
        self.tenant.save(update_fields=["vacation_message"])
        self.assertEqual(
            missing_shop_translations(self.tenant, "fr"),
            [("tenant", "vacation_message", self.tenant.pk)],
        )
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.vacation_message, "Gesloten tot 19 augustus.")
        self.faq.refresh_from_db()
        self.assertEqual(self.faq.question, "Kan ik afhalen?")

    def test_tenant_default_language_is_not_content_language(self) -> None:
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "de"
        self.tenant.save(update_fields=["language_pack", "default_language"])
        self.assertIn(
            ("tenant", "vacation_message", self.tenant.pk),
            missing_shop_translations(self.tenant, "de"),
        )

    def test_inactive_faq_does_not_block_and_deleting_faq_removes_translations(self) -> None:
        self.faq_text("question")
        FaqItem.objects.filter(pk=self.faq.pk).update(is_active=False)
        kinds = {kind for kind, _, _ in missing_shop_translations(self.tenant, "en")}
        self.assertEqual(kinds, {"tenant"})
        self.faq.delete()
        self.assertFalse(FaqItemTranslation.objects.exists())
