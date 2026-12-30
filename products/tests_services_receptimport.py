"""Eerst alle receptinvoer valideren, daarna pas opslaan."""

from __future__ import annotations

import copy
import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from products.models import Product
from products.services.receptimport import laad_receptinhoud
from products.services.receptinhoud import valideer_receptinhoud
from products.tests_services_receptinhoud import INHOUD


class ReceptImportSchemaTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Product.objects.create(
            tenant=self.tenant, name="Testrecept", is_digitaal=True
        )
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "invoer.json"

    def _run(self, data: Any, *, apply: bool = False) -> str:
        self.path.write_text(json.dumps(data), encoding="utf-8")
        output = StringIO()
        call_command(
            "vul_receptinhoud",
            tenant=self.tenant.slug,
            bestand=str(self.path),
            apply=apply,
            stdout=output,
        )
        return output.getvalue()

    def test_invalid_envelopes_and_canonical_ids_are_input_errors(self) -> None:
        cases: list[Any] = [
            [],
            None,
            {},
            {"recepten": []},
            {"recepten": {}, "extra": 1},
            {"recepten": {}, "_uitleg": None},
        ]
        for key in ("0", "01", "+1", "1.0", "-1", "9" * 20):
            cases.append({"recepten": {key: {"naam": "Test", "recept": INHOUD}}})
        for row in (
            None,
            {},
            {"recept": INHOUD},
            {"naam": False, "recept": INHOUD},
            {"naam": "Test", "recept": INHOUD, "bron": None},
            {"naam": "Test", "recept": INHOUD, "extra": 1},
        ):
            cases.append({"recepten": {str(self.recept.pk): row}})
        for data in cases:
            with self.subTest(data=data), self.assertRaises(CommandError):
                self._run(data)
        self.assertFalse(ActivityLog.objects.filter(tenant=self.tenant).exists())

    def test_version_and_stored_text_are_strict(self) -> None:
        cases = [{**INHOUD, "versie": value} for value in (True, 1.0)]
        cases += [{**INHOUD, "ondertitel": value} for value in ("\x00", "\ud800")]
        cases += [
            {**INHOUD, "tijden": {"bakken": value}}
            for value in ("PT1H\n", "PT" + "9" * 198 + "M", "PT" + "9" * 5000 + "M")
        ]
        for data in cases:
            with self.subTest(data=data), self.assertRaises(ValidationError):
                valideer_receptinhoud(data)

    def test_bad_later_row_or_foreign_target_is_rejected_before_product_save(self) -> None:
        other = Product.objects.create(
            tenant=self.other_tenant, name="Ander recept", is_digitaal=True
        )
        tweede = Product.objects.create(tenant=self.tenant, name="Tweede recept", is_digitaal=True)
        for target, content in ((other, INHOUD), (tweede, {"versie": 9})):
            data = {
                "recepten": {
                    str(self.recept.pk): {"naam": "Test", "recept": INHOUD},
                    str(target.pk): {"naam": "Tweede", "recept": content},
                }
            }
            with (
                self.subTest(target=target.pk),
                patch.object(Product, "save", side_effect=AssertionError("write bereikt")),
            ):
                with self.assertRaises(CommandError):
                    self._run(data, apply=True)
            self.recept.refresh_from_db()
            self.assertEqual(self.recept.recept_inhoud, {})

    def test_empty_content_is_previewable_and_can_clear_content(self) -> None:
        self.recept.recept_inhoud = copy.deepcopy(INHOUD)
        self.recept.save(update_fields=["recept_inhoud"])
        data = {"recepten": {str(self.recept.pk): {"naam": "Test", "recept": {}}}}
        self.assertIn("0 secties", self._run(data))
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.recept_inhoud, INHOUD)
        self._run(data, apply=True)
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.recept_inhoud, {})

    def test_laad_receptinhoud_has_no_write_and_reports_file_errors(self) -> None:
        with self.assertRaises(ValidationError):
            laad_receptinhoud(self.tenant, self.path)
        self.path.write_text(
            json.dumps({"recepten": {str(self.recept.pk): {"naam": "Test", "recept": INHOUD}}})
        )
        self.assertEqual(laad_receptinhoud(self.tenant, self.path)[0][0], self.recept)
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.recept_inhoud, {})
        for raw in (b"\xff", b"{", b'{"recepten":{},"recepten":{}}'):
            self.path.write_bytes(raw)
            with self.subTest(raw=raw), self.assertRaises(CommandError):
                call_command(
                    "vul_receptinhoud",
                    tenant=self.tenant.slug,
                    bestand=str(self.path),
                    stdout=StringIO(),
                )

    def test_log_id_limit_is_checked_before_product_save(self) -> None:
        groot = Product.objects.create(
            pk=2**31, tenant=self.tenant, name="Groot ID", is_digitaal=True
        )
        data = {"recepten": {str(groot.pk): {"naam": "Test", "recept": INHOUD}}}
        for apply in (False, True):
            with (
                self.subTest(apply=apply),
                patch.object(Product, "save", side_effect=AssertionError("write bereikt")),
                self.assertRaises(CommandError),
            ):
                self._run(data, apply=apply)
        groot.delete()

    def test_duration_text_limit_remains_renderable(self) -> None:
        from shop.services.receptpagina import duur_tekst

        duur = "PT" + "9" * 197 + "M"
        data = {**INHOUD, "tijden": {"bakken": duur}}
        self.assertEqual(valideer_receptinhoud(data), data)
        self.assertTrue(duur_tekst(duur).endswith("minuten"))
