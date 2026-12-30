"""De cataloguslezer behoudt informatie die tijdens compilatie verloren gaat."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import SimpleTestCase

from scripts.i18n_catalog import CatalogError, read_catalog


class CatalogReaderTests(SimpleTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "fixture.po"
        header = Path(__file__).resolve().parents[1] / "locale/fr/LC_MESSAGES/django.po"
        # Alleen de kop (eerste blok): de echte catalogus groeit met elke tekstbatch.
        self.header = header.read_text(encoding="utf-8").split("\n\n", 1)[0] + "\n"

    def write(self, body: str) -> None:
        self.path.write_text(self.header + "\n" + body, encoding="utf-8")

    def test_context_unicode_escaped_quotes_multiline_and_plural_are_preserved(self) -> None:
        self.write(
            'msgctxt "kaart"\nmsgid ""\n"Proef zegt \\""\n"hallo\\""\n'
            'msgstr "Élodie zegt \\"bonjour\\""\n\n'
            '#, python-format\nmsgid "%(n)s proef"\nmsgid_plural "%(n)s proeven"\n'
            'msgstr[0] "%(n)s exemple"\nmsgstr[1] "%(n)s exemples"\n'
        )
        before = self.path.read_bytes()
        catalog = read_catalog(self.path)
        self.assertEqual(catalog.language, "fr")
        self.assertEqual(catalog.plural_indices, (0, 0, 1))
        message = catalog.messages[("kaart", 'Proef zegt "hallo"', None)]
        self.assertEqual(message.forms, {0: 'Élodie zegt "bonjour"'})
        plural = catalog.messages[(None, "%(n)s proef", "%(n)s proeven")]
        self.assertEqual(plural.forms, {0: "%(n)s exemple", 1: "%(n)s exemples"})
        self.assertFalse(plural.fuzzy)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_fuzzy_and_empty_forms_remain_visible_but_obsolete_text_does_not(self) -> None:
        self.write(
            '#, fuzzy\nmsgid "Onzeker"\nmsgstr "Incertain"\n\n'
            'msgid "Nog leeg"\nmsgstr ""\n\n'
            '#~ msgid "Vervallen"\n#~ msgstr "Ancien"\n'
        )
        catalog = read_catalog(self.path)
        self.assertEqual(len(catalog.messages), 2)
        self.assertTrue(catalog.messages[(None, "Onzeker", None)].fuzzy)
        self.assertEqual(catalog.messages[(None, "Nog leeg", None)].forms, {0: ""})

    def test_same_source_in_distinct_contexts_is_not_merged(self) -> None:
        self.write(
            'msgctxt "werkwoord"\nmsgid "Open"\nmsgstr "Ouvrir"\n\n'
            'msgctxt "status"\nmsgid "Open"\nmsgstr "Ouvert"\n'
        )
        self.assertEqual(len(read_catalog(self.path).messages), 2)

    def test_broken_or_duplicate_input_fails(self) -> None:
        for body in (
            'msgid "Kapotte quote\nmsgstr "Test"\n',
            'msgid "Dubbel"\nmsgstr "Un"\n\nmsgid "Dubbel"\nmsgstr "Deux"\n',
        ):
            with self.subTest(body=body):
                self.write(body)
                with self.assertRaises(CatalogError):
                    read_catalog(self.path)

    def test_missing_tool_and_invalid_utf8_fail(self) -> None:
        self.write('msgid "Proef"\nmsgstr "Exemple"\n')
        with patch("scripts.i18n_catalog.shutil.which", return_value=None):
            with self.assertRaisesMessage(CatalogError, "gettext"):
                read_catalog(self.path)
        self.path.write_bytes(self.path.read_bytes() + b'\nmsgid "Fout"\nmsgstr "\xff"\n')
        with self.assertRaises(CatalogError):
            read_catalog(self.path)
