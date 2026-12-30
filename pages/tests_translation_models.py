"""Vertaalde pagina-, sectie- en itemteksten (COMMIT_33)."""

from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from core.test_base import TwoTenantTestCase
from core.translation_content import (
    ContentContractError,
    PreparedText,
    object_source_hash,
    validate_prepared_text,
)
from core.translation_models import TranslatedText
from pages.models import (
    Page,
    PageSection,
    PageSectionItem,
    PageSectionItemTranslation,
    PageSectionTranslation,
    PageTranslation,
)


class PageTranslationModelTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.page = Page.objects.create(
            tenant=self.tenant,
            title="Over ons",
            slug="vertaal-over-ons",
            content="<p>Wij bakken.</p>",
        )
        self.first = PageSection.objects.create(
            tenant=self.tenant, page=self.page, order=1, heading="Ons brood", body="<p>Desem.</p>"
        )
        self.second = PageSection.objects.create(
            tenant=self.tenant, page=self.page, order=2, heading="Vragen"
        )
        self.item = PageSectionItem.objects.create(
            tenant=self.tenant,
            section=self.second,
            order=1,
            title="Wanneer open?",
            body="<p>Za.</p>",
        )
        other_page = Page.objects.create(
            tenant=self.other_tenant, title="Anders", slug="vertaal-anders"
        )
        self.other_section = PageSection.objects.create(
            tenant=self.other_tenant, page=other_page, heading="Elders"
        )

    def record(
        self, model: type[TranslatedText], source: Any, kind: str, veld: str, **changes: object
    ) -> TranslatedText:
        relations: dict[type[TranslatedText], str] = {
            PageTranslation: "page",
            PageSectionTranslation: "section",
        }
        relation = relations.get(model, "item")
        values: dict[str, object] = {
            "tenant": self.tenant,
            relation: source,
            "field": veld,
            "language": "en",
            "text": "Translated",
            "source_hash": object_source_hash(source, kind, veld),
            "translation_version": 1,
        }
        values.update(changes)
        return model._default_manager.create(**values)

    def test_record_belongs_to_the_right_page_and_tenant(self) -> None:
        self.record(PageTranslation, self.page, "page", "title", text="About us")
        self.record(PageSectionTranslation, self.first, "page_section", "heading")
        self.record(PageSectionItemTranslation, self.item, "page_section_item", "title")
        with self.assertRaises(ValueError):
            self.record(PageSectionTranslation, self.other_section, "page_section", "heading")
        with self.assertRaises(ValueError):
            self.record(PageTranslation, self.page, "page", "content", tenant=self.other_tenant)
        self.assertEqual(self.page.translations.get().text, "About us")
        self.assertFalse(PageTranslation.objects.for_tenant(self.other_tenant).exists())

    def test_existing_sections_order_and_ids_stay_intact(self) -> None:
        before = list(
            PageSection.objects.filter(page=self.page).values_list("id", "order", "heading")
        )
        items = list(PageSectionItem.objects.values_list("id", "order", "title"))
        self.record(
            PageSectionTranslation, self.first, "page_section", "body", text="<p>Sourdough.</p>"
        )
        self.record(PageSectionTranslation, self.second, "page_section", "heading", language="de")
        self.record(
            PageSectionItemTranslation, self.item, "page_section_item", "body", language="fr"
        )
        self.assertEqual(
            list(PageSection.objects.filter(page=self.page).values_list("id", "order", "heading")),
            before,
        )
        self.assertEqual(list(PageSectionItem.objects.values_list("id", "order", "title")), items)

    def test_unique_and_allowlist_are_enforced_by_the_database(self) -> None:
        self.record(PageTranslation, self.page, "page", "title")
        cases: tuple[tuple[Any, ...], ...] = (
            (PageTranslation, self.page, "page", "title", {}),
            (PageTranslation, self.page, "page", "title", {"field": "slug", "language": "de"}),
            (
                PageSectionTranslation,
                self.first,
                "page_section",
                "heading",
                {"field": "ondertekening"},
            ),
            (
                PageSectionItemTranslation,
                self.item,
                "page_section_item",
                "title",
                {"language": "nl"},
            ),
            (
                PageSectionItemTranslation,
                self.item,
                "page_section_item",
                "title",
                {"translation_version": 0},
            ),
        )
        for model, source, kind, field, changes in cases:
            with self.subTest(model=model.__name__, changes=changes):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    self.record(model, source, kind, field, **changes)

    def test_signature_and_links_are_not_translatable_text(self) -> None:
        for field in ("ondertekening", "link_url", "slug"):
            with self.subTest(field=field), self.assertRaises(ContentContractError):
                object_source_hash(self.first, "page_section", field)

    def test_html_body_goes_through_the_contract(self) -> None:
        prepared = PreparedText(
            kind="page_section",
            field="body",
            language="de",
            source_hash=object_source_hash(self.first, "page_section", "body"),
            translation_version=1,
            text="<p>Sauerteig.</p><script>x()</script>",
        )
        with self.assertRaises(ContentContractError):
            validate_prepared_text(prepared, current_source=self.first.body)

    def test_deleting_a_section_removes_only_its_translations(self) -> None:
        self.record(PageTranslation, self.page, "page", "title")
        self.record(PageSectionTranslation, self.first, "page_section", "heading")
        self.record(PageSectionItemTranslation, self.item, "page_section_item", "title")
        self.second.delete()
        self.assertFalse(PageSectionItemTranslation.objects.exists())
        self.assertEqual(PageSectionTranslation.objects.count(), 1)
        self.assertEqual(PageTranslation.objects.count(), 1)
