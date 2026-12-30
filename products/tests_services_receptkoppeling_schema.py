"""Preview en apply accepteren uitsluitend een compleet, geldig koppelvoorstel."""

from __future__ import annotations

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
from products.services.receptimport import laad_receptkoppelingen
from products.services.receptkoppeling import valideer_receptproducten, zet_receptproducten


class ReceptKoppelingSchemaTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Product.objects.create(tenant=self.tenant, name="Recept", is_digitaal=True)
        self.product = Product.objects.create(tenant=self.tenant, name="Meel")
        self.vreemd = Product.objects.create(tenant=self.other_tenant, name="Ander meel")
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "koppelingen.json"

    def _run(self, data: Any, *, apply: bool = False) -> str:
        self.path.write_text(json.dumps(data), encoding="utf-8")
        output = StringIO()
        call_command(
            "vul_receptkoppeling",
            tenant=self.tenant.slug,
            bestand=str(self.path),
            apply=apply,
            stdout=output,
        )
        return output.getvalue()

    def test_service_rejects_coerced_or_repeated_ids(self) -> None:
        invalid: list[Any] = [
            None,
            {},
            "1",
            [True],
            [False],
            [str(self.product.pk)],
            [float(self.product.pk)],
            [0],
            [-1],
            [2**63],
            [self.product.pk, self.product.pk],
            [[self.product.pk]],
        ]
        for ids in invalid:
            with self.subTest(ids=ids), self.assertRaises(ValidationError):
                zet_receptproducten(self.recept, ids)
        self.assertFalse(self.recept.producten_in_recept.exists())

    def test_invalid_later_row_is_rejected_before_first_mutation(self) -> None:
        tweede = Product.objects.create(tenant=self.tenant, name="Tweede", is_digitaal=True)
        for ids in ([self.vreemd.pk], [self.recept.pk], [float(self.product.pk)]):
            data = {
                "recepten": {
                    str(self.recept.pk): {"naam": "Recept", "producten": [self.product.pk]},
                    str(tweede.pk): {"naam": "Tweede", "producten": ids},
                }
            }
            for apply in (False, True):
                with (
                    self.subTest(ids=ids, apply=apply),
                    patch(
                        "products.management.commands.vul_receptkoppeling.zet_receptproducten",
                        side_effect=AssertionError("mutatie bereikt"),
                    ),
                    self.assertRaises(CommandError),
                ):
                    self._run(data, apply=apply)
        self.assertFalse(ActivityLog.objects.filter(tenant=self.tenant).exists())

    def test_malformed_envelopes_are_command_errors(self) -> None:
        cases: list[Any] = [None, [], {}, {"recepten": []}, {"recepten": {}, "extra": 1}]
        for row in (
            None,
            {},
            {"naam": "Recept", "producten": None},
            {"naam": "Recept", "producten": [], "bron": "onbekend"},
        ):
            cases.append({"recepten": {str(self.recept.pk): row}})
        for data in cases:
            with self.subTest(data=data), self.assertRaises(CommandError):
                self._run(data)

    def test_empty_list_previews_then_clears_and_repeated_apply_is_unchanged(self) -> None:
        zet_receptproducten(self.recept, [self.product.pk])
        data = {"recepten": {str(self.recept.pk): {"naam": "Recept", "producten": []}}}
        self.assertIn("- ", self._run(data))
        self.assertTrue(self.recept.producten_in_recept.exists())
        self._run(data, apply=True)
        self.assertFalse(self.recept.producten_in_recept.exists())
        self.assertIn("niets te doen", self._run(data, apply=True))
        self.assertEqual(ActivityLog.objects.filter(tenant=self.tenant).count(), 1)

    def test_read_only_services_validate_targets_without_linking(self) -> None:
        self.assertEqual(
            valideer_receptproducten(self.recept, [self.product.pk]), [self.product.pk]
        )
        for recept, ids in ((self.product, []), (self.recept, [self.vreemd.pk])):
            with self.subTest(recept=recept), self.assertRaises(ValidationError):
                valideer_receptproducten(recept, ids)
        data = {"recepten": {str(self.recept.pk): {"naam": "Test", "producten": [self.product.pk]}}}
        self.path.write_text(json.dumps(data))
        self.assertEqual(laad_receptkoppelingen(self.tenant, self.path)[0][0], self.recept)
        self.assertFalse(self.recept.producten_in_recept.exists())
        self.path.write_text('{"recepten": {}, "recepten": {}}')
        with self.assertRaises(ValidationError):
            laad_receptkoppelingen(self.tenant, self.path)
        with self.assertRaises(CommandError):
            call_command("vul_receptkoppeling", tenant=self.tenant.slug, bestand=str(self.path))
