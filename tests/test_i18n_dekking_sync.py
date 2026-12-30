"""De vrijgave leest de rijen uit i18n/; de synccontrole vangt een kaart die verder is."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import SimpleTestCase

from scripts.i18n_dekking_sync import DEKKING, RIJEN, check, rows_from_markdown

KAART = "| ID | Taak |\n|---|---|\n| K01 | Winkel |\n| M01 | Backoffice |\n"


class DekkingSyncTests(SimpleTestCase):
    def setUp(self) -> None:
        super().setUp()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for path in (DEKKING, RIJEN):
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        self.write(KAART, ["K01", "M01"])

    def write(self, kaart: str, rijen: list[str]) -> None:
        (self.root / DEKKING).write_text(kaart, encoding="utf-8")
        (self.root / RIJEN).write_text(json.dumps({"rijen": rijen}), encoding="utf-8")

    def test_equal_lists_pass(self) -> None:
        self.assertEqual(rows_from_markdown(KAART), ["K01", "M01"])
        self.assertEqual(check(self.root), [])

    def test_new_row_only_in_the_map_fails(self) -> None:
        self.write(KAART + "| K15 | Nieuw |\n", ["K01", "M01"])
        self.assertIn(f"ontbreekt in {RIJEN}: K15", check(self.root))

    def test_extra_or_reordered_rows_fail(self) -> None:
        self.write(KAART, ["K01", "M01", "G01"])
        self.assertIn("te veel: G01", check(self.root))
        self.write(KAART, ["M01", "K01"])
        self.assertNotEqual(check(self.root), [])

    def test_real_repository_is_in_sync(self) -> None:
        root = Path(__file__).resolve().parents[1]
        if (root / DEKKING).exists():  # in de image ontbreekt docs/; pre-commit dekt dat pad
            self.assertEqual(check(root), [])
