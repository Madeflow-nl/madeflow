"""Gesloten herkomstinvoer beschermt gekozen tenant en volledige preflight."""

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
from django.db import transaction

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from products.models import Product
from sourcing.models import Supplier
from sourcing.models_analyse import Analyse
from sourcing.models_certificaat import BioCertificaat
from sourcing.services.herkomst_invoer import valideer_herkomst
from sourcing.services.herkomst_vulling import VullingFout, maak_plan, pas_toe


class HerkomstSchemaTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Testleverancier")
        self.other_supplier = Supplier.objects.create(tenant=self.other_tenant, name="Andere test")
        self.product = Product.objects.create(tenant=self.tenant, name="Testproduct")
        self.row: dict[str, Any] = {
            "namen_in_madeflow": [self.supplier.name],
            "plaats": "Testplaats",
            "producten": [self.product.pk],
            "feiten": [{"sleutel": "Soort", "waarde": "Voorbeeld"}],
            "certificaat": {
                "nummer": "TEST-CERT",
                "geldig_van": "2020-01-01",
                "geldig_tot": "2021-01-01",
            },
            "analyses": [
                {
                    "product": self.product.pk,
                    "oogstjaar": 2020,
                    "rapportdatum": "2020-06-01",
                    "waarden": [{"sleutel": "Eiwit", "waarde": "10", "eenheid": "%"}],
                }
            ],
        }
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "invoer.json"

    def test_valideer_herkomst_preserves_valid_data_without_queries(self) -> None:
        with self.assertNumQueries(0):
            self.assertEqual(valideer_herkomst(self.row), self.row)

    def _assert_unchanged(self) -> None:
        self.supplier.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(self.supplier.plaats, "")
        self.assertIsNone(self.product.supplier_id)
        self.assertFalse(self.supplier.feiten.exists())
        self.assertFalse(BioCertificaat.objects.exists())
        self.assertFalse(Analyse.objects.exists())
        self.assertFalse(ActivityLog.objects.filter(tenant=self.tenant).exists())

    def test_certificate_cannot_set_model_identity_or_tenant_fields(self) -> None:
        for key, value in (
            ("tenant_id", self.other_tenant.pk),
            ("supplier_id", self.other_supplier.pk),
            ("pk", 999999),
            ("id", 999999),
            ("tenant", self.other_tenant.pk),
        ):
            for apply in (False, True):
                row = copy.deepcopy(self.row)
                row["certificaat"][key] = value
                with self.subTest(key=key, apply=apply), transaction.atomic():
                    with self.assertRaises(VullingFout):
                        (pas_toe if apply else maak_plan)(self.tenant, row)
                    self._assert_unchanged()

    def test_malformed_nested_values_never_reach_product_save(self) -> None:
        cases: list[tuple[str, Any]] = [
            ("namen_in_madeflow", []),
            ("namen_in_madeflow", [None]),
            ("plaats", None),
            ("producten", [True]),
            ("producten", [1.0]),
            ("producten", ["1"]),
            ("producten", [-1]),
            ("producten", [2**63]),
            ("producten", [self.product.pk] * 2),
            ("feiten", [None]),
            ("feiten", [{"sleutel": "", "waarde": "x"}]),
            ("certificaat", {}),
            ("certificaat", False),
            ("analyses", [{}]),
            ("extra", 1),
        ]
        for key, value in cases:
            row = {**self.row, key: value}
            with self.subTest(key=key, value=value):
                with patch.object(Product, "save", side_effect=AssertionError("write bereikt")):
                    with self.assertRaises(VullingFout):
                        pas_toe(self.tenant, row)
                self._assert_unchanged()

    def test_invalid_dates_lengths_and_analysis_duplicates_are_rejected(self) -> None:
        for key, value in (
            ("geldig_van", "20200101"),
            ("geldig_tot", "2019-01-01"),
            ("geldig_van", "2020-02-31"),
            ("nummer", "x" * 81),
            ("traces_url", "https://example.com/test"),
        ):
            row = copy.deepcopy(self.row)
            row["certificaat"][key] = value
            with self.subTest(key=key), self.assertRaises(VullingFout):
                maak_plan(self.tenant, row)
        patch_cases: tuple[dict[str, Any], ...] = (
            {"oogstjaar": True},
            {"oogstjaar": 32768},
            {"waarden": []},
            {"waarden": [{"sleutel": "x", "waarde": "y" * 41}]},
            {"bron_url": "geen-url"},
        )
        for patch_data in patch_cases:
            row = copy.deepcopy(self.row)
            row["analyses"][0].update(patch_data)
            with self.subTest(patch_data=patch_data), self.assertRaises(VullingFout):
                maak_plan(self.tenant, row)
        row = copy.deepcopy(self.row)
        row["analyses"] *= 2
        with self.assertRaises(VullingFout):
            maak_plan(self.tenant, row)

    def test_preview_and_apply_reject_invalid_late_analysis_without_any_write(self) -> None:
        for tekst in ("x" * 121, "\x00", "\ud800"):
            row = copy.deepcopy(self.row)
            tweede = {**row["analyses"][0], "partij": "tweede"}
            if len(tekst) > 120:
                tweede["lab"] = tekst
            else:
                tweede["waarden"] = [{"sleutel": "Test", "waarde": tekst}]
            row["analyses"].append(tweede)
            self.path.write_text(json.dumps({"leveranciers": [row]}))
            for apply in (False, True):
                with (
                    self.subTest(apply=apply, tekst=repr(tekst)),
                    patch.object(Product, "save", side_effect=AssertionError("write bereikt")),
                ):
                    with self.assertRaises(CommandError):
                        call_command(
                            "vul_herkomst",
                            tenant=self.tenant.slug,
                            bestand=str(self.path),
                            leverancier=self.supplier.name,
                            apply=apply,
                            stdout=StringIO(),
                        )
                self._assert_unchanged()

    def test_valid_optional_and_empty_semantics_and_existing_rows_are_checked(self) -> None:
        pas_toe(self.tenant, self.row)
        self.assertTrue(maak_plan(self.tenant, self.row).leeg)
        row = copy.deepcopy(self.row)
        row["certificaat"]["geldig_tot"] = "2019-01-01"
        with self.assertRaises(VullingFout):
            maak_plan(self.tenant, row)
        row = copy.deepcopy(self.row)
        row["analyses"][0]["waarden"] = []
        with self.assertRaises(VullingFout):
            maak_plan(self.tenant, row)
        pas_toe(self.tenant, {"namen_in_madeflow": [self.supplier.name], "certificaat": None})
        self.assertFalse(self.supplier.feiten.exists())
        self.product.refresh_from_db()
        self.assertEqual(self.product.supplier_id, self.supplier.pk)

    def test_existing_certificate_for_other_supplier_is_not_idempotence(self) -> None:
        other = Supplier.objects.create(tenant=self.tenant, name="Tweede leverancier")
        BioCertificaat.objects.create(
            tenant=self.tenant,
            supplier=other,
            nummer="TEST-CERT",
            geldig_van="2020-01-01",
            geldig_tot="2021-01-01",
        )
        with self.assertRaises(VullingFout):
            maak_plan(self.tenant, self.row)

    def test_malformed_unselected_row_stops_before_apply(self) -> None:
        self.path.write_text(
            json.dumps({"leveranciers": [self.row, {"namen_in_madeflow": [None]}]})
        )
        with self.assertRaises(CommandError):
            call_command(
                "vul_herkomst",
                tenant=self.tenant.slug,
                bestand=str(self.path),
                leverancier=self.supplier.name,
                apply=True,
                stdout=StringIO(),
            )
        self._assert_unchanged()

    def test_lists_fit_the_existing_order_field(self) -> None:
        for key in ("feiten", "waarden"):
            row = copy.deepcopy(self.row)
            target = row if key == "feiten" else row["analyses"][0]
            target[key] = [{"sleutel": "Test", "waarde": "Voorbeeld"}] * 32768
            self.assertEqual(valideer_herkomst(row), row)
            target[key].append({"sleutel": "Te veel", "waarde": "Voorbeeld"})
            with self.subTest(key=key), self.assertRaises(ValidationError):
                valideer_herkomst(row)

    def test_supplier_log_id_limit_is_checked_before_any_write(self) -> None:
        groot = Supplier.objects.create(pk=2**31, tenant=self.tenant, name="Groot ID")
        row = {"namen_in_madeflow": [groot.name], "producten": [self.product.pk]}
        self.path.write_text(json.dumps({"leveranciers": [row]}))
        for apply in (False, True):
            with (
                self.subTest(apply=apply),
                patch.object(Product, "save", side_effect=AssertionError("write bereikt")),
                self.assertRaises(CommandError),
            ):
                call_command(
                    "vul_herkomst",
                    tenant=self.tenant.slug,
                    bestand=str(self.path),
                    leverancier=groot.name,
                    apply=apply,
                    stdout=StringIO(),
                )
        self._assert_unchanged()
