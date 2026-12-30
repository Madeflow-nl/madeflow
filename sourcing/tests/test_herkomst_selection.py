"""Dubbelzinnige bronregels en leveranciers mogen geen verkeerde mutatie veroorzaken."""

from __future__ import annotations

import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import CommandError, call_command

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from products.models import Product
from sourcing.models import Supplier
from sourcing.services.herkomst_vulling import VullingFout, vind_leverancier


class HerkomstSelectionTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Testleverancier")
        self.product = Product.objects.create(tenant=self.tenant, name="Testproduct")
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.file = Path(directory.name) / "herkomst.json"
        self.row = {
            "namen_in_madeflow": [self.supplier.name],
            "plaats": "Testplaats",
            "producten": [self.product.pk],
        }

    def _run(self, *, choice: str = "", apply: bool = True) -> str:
        output = StringIO()
        call_command(
            "vul_herkomst",
            tenant=self.tenant.slug,
            bestand=str(self.file),
            leverancier=choice or self.supplier.name,
            apply=apply,
            stdout=output,
        )
        return output.getvalue()

    def _unchanged(self) -> None:
        self.supplier.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(self.supplier.plaats, "")
        self.assertIsNone(self.product.supplier_id)
        self.assertFalse(ActivityLog.objects.filter(action="herkomst_ingelezen").exists())

    def test_duplicate_matching_rows_are_rejected_before_writing(self) -> None:
        self.file.write_text(
            json.dumps({"leveranciers": [self.row, {**self.row, "producten": [999999]}]})
        )
        with self.assertRaises(CommandError):
            self._run()
        self._unchanged()

    def test_multiple_suppliers_for_one_row_are_rejected_in_preview_and_apply(self) -> None:
        other = Supplier.objects.create(tenant=self.tenant, name="Tweede Testleverancier")
        self.row["namen_in_madeflow"] = [self.supplier.name, other.name]
        self.file.write_text(json.dumps({"leveranciers": [self.row]}))
        for apply in (False, True):
            with self.subTest(apply=apply), self.assertRaises(CommandError):
                self._run(choice=other.name, apply=apply)
        self._unchanged()
        other.refresh_from_db()
        self.assertEqual(other.plaats, "")

    def test_case_variant_rows_in_database_are_ambiguous(self) -> None:
        Supplier.objects.create(tenant=self.tenant, name=self.supplier.name.upper())
        with self.assertRaises(VullingFout):
            vind_leverancier(self.tenant, self.row)

    def test_repeated_alias_for_one_active_target_is_allowed(self) -> None:
        inactive = Supplier.objects.create(
            tenant=self.tenant, name="Inactieve Alias", is_active=False
        )
        Supplier.objects.create(tenant=self.other_tenant, name=self.supplier.name)
        self.row["namen_in_madeflow"] = [
            inactive.name,
            self.supplier.name,
            self.supplier.name.upper(),
        ]
        self.assertEqual(vind_leverancier(self.tenant, self.row), self.supplier)

    def test_log_failure_rolls_back_database_changes_and_emits_no_success(self) -> None:
        self.file.write_text(json.dumps({"leveranciers": [self.row]}))
        output = StringIO()
        with patch(
            "sourcing.management.commands.vul_herkomst.log_activity",
            side_effect=RuntimeError("testlogfout"),
        ):
            with self.assertRaisesMessage(RuntimeError, "testlogfout"):
                call_command(
                    "vul_herkomst",
                    tenant=self.tenant.slug,
                    bestand=str(self.file),
                    leverancier=self.supplier.name,
                    apply=True,
                    stdout=output,
                )
        self._unchanged()
        self.assertNotIn("GESCHREVEN", output.getvalue())
