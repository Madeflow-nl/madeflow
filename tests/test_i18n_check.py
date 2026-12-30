"""Een bouwbare catalogus is pas bruikbaar als bron, manifest en vertalingen overeenkomen."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from django.test import SimpleTestCase

from scripts.i18n_catalog import CatalogError
from scripts.i18n_check import _placeholders, check_catalogs


class CatalogCheckTests(SimpleTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.manifest = self.root / "i18n/batches.json"
        self.manifest.parent.mkdir(parents=True)
        self.records: list[dict[str, Any]] = [
            {
                "domain": "django",
                "context": None,
                "msgid": "%(n)s proef",
                "plural": "%(n)s proeven",
                "translations": {
                    language: [f"%(n)s {language}-proef", f"%(n)s {language}-proeven"]
                    for language in ("nl", "en", "de", "fr")
                },
            },
            {
                "domain": "djangojs",
                "context": "actie",
                "msgid": "Open proef",
                "plural": None,
                "translations": {
                    language: [f"{language}-open"] for language in ("nl", "en", "de", "fr")
                },
            },
        ]
        self.records[0]["translations"]["nl"] = ["%(n)s proef", "%(n)s proeven"]
        self.records[1]["translations"]["nl"] = ["Open proef"]
        self.data: dict[str, Any] = {
            "schema_version": 1,
            "languages": ["nl", "en", "de", "fr"],
            "batches": [{"id": "proef", "status": "implemented", "messages": self.records}],
        }
        self.save_manifest()
        for language in self.data["languages"]:
            for domain in ("django", "djangojs"):
                path = self.po(language, domain)
                path.parent.mkdir(parents=True, exist_ok=True)
                header = (
                    Path(__file__).resolve().parents[1]
                    / "locale"
                    / language
                    / "LC_MESSAGES"
                    / f"{domain}.po"
                )
                text = header.read_text().split("\n\n", 1)[0] + "\n"
                for item in self.records:
                    if item["domain"] != domain:
                        continue
                    text += "\n"
                    if item["context"] is not None:
                        text += "msgctxt " + json.dumps(item["context"]) + "\n"
                    text += "msgid " + json.dumps(item["msgid"]) + "\n"
                    if item["plural"] is not None:
                        text += "msgid_plural " + json.dumps(item["plural"]) + "\n"
                    for index, value in enumerate(item["translations"][language]):
                        field = f"msgstr[{index}]" if item["plural"] else "msgstr"
                        text += field + " " + json.dumps(value) + "\n"
                path.write_text(text, encoding="utf-8")
        (self.root / "copy.py").write_text('ngettext("%(n)s proef", "%(n)s proeven", n)\n')
        (self.root / "copy.js").write_text('pgettext("actie", "Open proef");\n')

    def po(self, language: str, domain: str = "django") -> Path:
        return self.root / "locale" / language / "LC_MESSAGES" / f"{domain}.po"

    def save_manifest(self) -> None:
        self.manifest.write_text(json.dumps(self.data), encoding="utf-8")

    def test_complete_sources_manifest_and_four_languages_pass_without_writes(self) -> None:
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(check_catalogs(self.root), 2)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_missing_french_empty_plural_fuzzy_or_wrong_placeholder_fail(self) -> None:
        path = self.po("fr")
        original = path.read_text()
        for contents in (
            original.split('\nmsgid "%(n)s proef"')[0],
            original.replace('msgstr[1] "%(n)s fr-proeven"', 'msgstr[1] ""'),
            original.replace('msgid "%(n)s proef"', '#, fuzzy\nmsgid "%(n)s proef"'),
            original.replace("%(n)s fr-proef", "%(a)s fr-proef"),
            original.replace("%(n)s fr-proef", "%(n)d fr-proef"),
        ):
            with self.subTest(contents=contents):
                path.write_text(contents)
                with self.assertRaises(CatalogError):
                    check_catalogs(self.root)
        path.write_text(original)

    def test_new_source_and_duplicate_owner_fail(self) -> None:
        (self.root / "new.py").write_text('gettext("Onbekende proef")\n')
        with self.assertRaises(CatalogError):
            check_catalogs(self.root)
        (self.root / "new.py").unlink()
        duplicate = copy.deepcopy(self.data["batches"][0])
        duplicate["id"] = "tweede"
        self.data["batches"].append(duplicate)
        self.save_manifest()
        with self.assertRaises(CatalogError):
            check_catalogs(self.root)

    def test_planned_text_and_test_sources_do_not_claim_active_coverage(self) -> None:
        planned = copy.deepcopy(self.data["batches"][0])
        planned.update(id="later", status="planned")
        planned["messages"][0]["msgid"] = "Nog bouwen"
        self.data["batches"].append(planned)
        self.save_manifest()
        (self.root / "tests.py").write_text('gettext("Testtekst")\n')
        self.assertEqual(check_catalogs(self.root), 2)

    def test_wrong_plural_header_and_removed_source_fail(self) -> None:
        path = self.po("fr", "djangojs")
        original = path.read_text()
        path.write_text(original.replace("nplurals=2", "nplurals=3"))
        with self.assertRaises(CatalogError):
            check_catalogs(self.root)
        path.write_text(original)
        (self.root / "copy.js").write_text("// weggehaald\n")
        with self.assertRaises(CatalogError):
            check_catalogs(self.root)

    def test_named_placeholder_signature_preserves_types_and_escaped_literals(self) -> None:
        source = "%(n)s voor {naam!r:>10}, 50%% en {{letterlijk}}"
        translated = "{naam!r:>10}: %(n)s, 50%% {{letterlijk}}"
        self.assertEqual(_placeholders(source), _placeholders(translated))
        self.assertNotEqual(
            _placeholders(source), _placeholders(translated.replace("%(n)s", "%(n)d"))
        )
        with self.assertRaises(CatalogError):
            _placeholders("Onvolledig %(n)q")
