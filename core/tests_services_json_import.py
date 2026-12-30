"""Parsergrenzen voor beheerbestanden, zonder database of organisatiefixtures."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from core.services.json_import import lees_json_object


class JsonImportTests(SimpleTestCase):
    def setUp(self) -> None:
        super().setUp()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.json"

    def test_valid_object_is_preserved(self) -> None:
        self.path.write_text('{"tekst":"één","lijst":[1,null,true,{}]}', encoding="utf-8")
        self.assertEqual(
            lees_json_object(self.path), {"tekst": "één", "lijst": [1, None, True, {}]}
        )

    def test_missing_file_and_directory_are_input_errors(self) -> None:
        for path in (self.path, self.path.parent):
            with self.subTest(path=path), self.assertRaises(ValidationError):
                lees_json_object(path)

    def test_decode_structure_and_ambiguous_values_are_rejected(self) -> None:
        for raw in (
            b"\xff",
            b"{",
            b"[]",
            b"null",
            b"false",
            b'"tekst"',
            b'{"a":1,"a":2}',
            b'{"a":{"b":1,"b":2}}',
            b'{"a":NaN}',
            b'{"a":Infinity}',
            b'{"a":-Infinity}',
            b'{"a":1e400}',
            b'{"a":' + b"9" * 5000 + b"}",
        ):
            with self.subTest(raw=raw[:40]):
                self.path.write_bytes(raw)
                with self.assertRaises(ValidationError):
                    lees_json_object(self.path)
