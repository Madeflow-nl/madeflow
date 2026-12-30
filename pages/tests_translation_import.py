"""Gecontroleerde paginavertalingen toepassen (COMMIT_37)."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User

from core.models import ActivityLog
from core.services import translation_import as kern
from core.services.translation_import import TranslationImportError, TranslationImportItem
from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash
from pages.models import (
    Page,
    PageSection,
    PageSectionItem,
    PageSectionItemTranslation,
    PageSectionTranslation,
    PageTranslation,
)
from pages.translation_import import import_page_translations


class PageTranslationImportTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = User.objects.create_superuser(
            "platform", password="x-wachtwoord-1"
        )  # noqa: S106
        self.page = Page.objects.create(
            tenant=self.tenant,
            title="Over ons",
            slug="import-over-ons",
            content="<p>Sinds 1998.</p>",
        )
        self.first = PageSection.objects.create(
            tenant=self.tenant, page=self.page, order=1, heading="Ons brood", body="<p>Desem.</p>"
        )
        self.second = PageSection.objects.create(
            tenant=self.tenant, page=self.page, order=2, heading="Vragen"
        )
        self.item = PageSectionItem.objects.create(
            tenant=self.tenant, section=self.second, order=1, title="Open?", body="<p>Za 8-14.</p>"
        )
        other_page = Page.objects.create(
            tenant=self.other_tenant, title="Anders", slug="imp-anders"
        )
        self.other_section = PageSection.objects.create(
            tenant=self.other_tenant, page=other_page, heading="Elders"
        )

    def item_for(
        self, source: Any, kind: str, veld: str, text: str, **changes: Any
    ) -> TranslationImportItem:
        values: dict[str, Any] = {
            "kind": kind,
            "object_id": source.pk,
            "field": veld,
            "language": "de",
            "source_hash": object_source_hash(source, kind, veld),
            "translation_version": 1,
            "text": text,
        }
        values.update(changes)
        return TranslationImportItem(**values)

    def items(self) -> list[TranslationImportItem]:
        return [
            self.item_for(self.page, "page", "content", "<p>Seit 1998.</p>"),
            self.item_for(self.first, "page_section", "heading", "Unser Brot"),
            self.item_for(self.item, "page_section_item", "body", "<p>Sa 8-14.</p>"),
        ]

    def run_import(self, items: list[TranslationImportItem], dry_run: bool = False) -> Any:
        return import_page_translations(
            tenant=self.tenant, actor=self.admin, items=items, dry_run=dry_run
        )

    def stored(self) -> int:
        return (
            PageTranslation.objects.count()
            + PageSectionTranslation.objects.count()
            + PageSectionItemTranslation.objects.count()
        )

    def snapshot(self) -> tuple[list[Any], list[Any], list[Any]]:
        return (
            list(Page.objects.for_tenant(self.tenant).order_by("pk").values()),
            list(PageSection.objects.for_tenant(self.tenant).order_by("pk").values()),
            list(PageSectionItem.objects.for_tenant(self.tenant).order_by("pk").values()),
        )

    def test_dry_run_writes_nothing(self) -> None:
        result = self.run_import(self.items(), dry_run=True)
        self.assertEqual(result.created, 3)
        self.assertEqual(self.stored(), 0)

    def test_import_keeps_ids_order_and_sources_and_audits(self) -> None:
        before = self.snapshot()
        self.assertEqual(self.run_import(self.items()).created, 3)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.page.translations.get().text, "<p>Seit 1998.</p>")
        self.assertEqual(
            ActivityLog.objects.filter(action="content_vertaling_toegepast").count(), 3
        )
        self.assertEqual(self.run_import(self.items()).unchanged, 3)

    def test_stale_source_rolls_back_everything(self) -> None:
        PageSection.objects.filter(pk=self.first.pk).update(heading="Ons nieuwe brood")
        with self.assertRaises(TranslationImportError) as caught:
            self.run_import(self.items())
        self.assertEqual((caught.exception.code, caught.exception.index), ("stale_source", 1))
        self.assertEqual(self.stored(), 0)

    def test_source_edit_between_check_and_lock_rolls_back(self) -> None:
        real = kern._validate
        calls = {"n": 0}

        def edit(*args: Any, **kwargs: Any) -> Any:
            calls["n"] += 1
            if calls["n"] == 2:
                PageSectionItem.objects.filter(pk=self.item.pk).update(body="<p>Zo dicht.</p>")
            return real(*args, **kwargs)

        with patch.object(kern, "_validate", side_effect=edit):
            with self.assertRaises(TranslationImportError) as caught:
                self.run_import(self.items())
        self.assertEqual(caught.exception.code, "stale_source")
        self.assertEqual(self.stored(), 0)

    def test_wrong_page_tenant_and_unsafe_html_are_refused(self) -> None:
        for code, bad in (
            (
                "unknown_object",
                self.item_for(self.other_section, "page_section", "heading", "Anders"),
            ),
            (
                "unsafe_markup",
                self.item_for(self.page, "page", "title", "<script>x()</script>Über uns"),
            ),
            (
                "unknown_kind",
                TranslationImportItem("product", self.page.pk, "title", "de", "0" * 64, 1, "x"),
            ),
        ):
            with self.subTest(code=code), self.assertRaises(TranslationImportError) as caught:
                self.run_import([*self.items(), bad])
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.stored(), 0)

    def test_page_importer_is_not_used(self) -> None:
        target = "pages.management.commands.importeer_paginablokken.Command.handle"
        with patch(target) as importer:
            self.run_import(self.items())
        importer.assert_not_called()
        self.assertEqual(PageSection.objects.filter(page=self.page).count(), 2)
