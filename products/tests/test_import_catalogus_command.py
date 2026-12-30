"""Tests voor ``manage.py import_catalogus``: dry-run standaard, ``--apply`` schrijft."""

from __future__ import annotations

import json
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError

from core.test_base import MadeFlowTestCase
from products.models import Product
from products.tests.test_services_catalog_import import CATALOGUS


class ImportCatalogusCommandTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.price_category.is_default = True
        self.price_category.save(update_fields=["is_default"])
        self.map = tempfile.TemporaryDirectory()
        self.addCleanup(self.map.cleanup)
        self.bestand = Path(self.map.name) / "koffie.json"
        self.bestand.write_text(json.dumps(CATALOGUS), encoding="utf-8")

    def _draai(self, *extra: str) -> str:
        uit = StringIO()
        call_command(
            "import_catalogus", str(self.bestand), "--tenant", self.tenant.slug, *extra, stdout=uit
        )
        return uit.getvalue()

    def test_zonder_apply_een_dry_run(self) -> None:
        uit = self._draai()
        self.assertIn("NIEUW BOOT-COL-B250", uit)
        self.assertIn("VOORRAAD LATER TELLEN Colombia Bonen 250 g (BOOT-COL-B250)", uit)
        self.assertIn("DRY-RUN, niets opgeslagen. 3 nieuw, 0 gewijzigd, 0 ongewijzigd.", uit)
        self.assertFalse(
            Product.objects.filter(tenant=self.tenant, sku__startswith="BOOT").exists()
        )

    def test_met_apply_staan_de_producten_er(self) -> None:
        uit = self._draai("--apply")
        self.assertNotIn("DRY-RUN", uit)
        self.assertEqual(
            Product.objects.filter(tenant=self.tenant, sku__startswith="BOOT").count(), 3
        )

    def test_onbekende_tenant_stopt(self) -> None:
        with self.assertRaisesMessage(CommandError, "Tenant 'bestaat-niet' bestaat niet."):
            call_command("import_catalogus", str(self.bestand), "--tenant", "bestaat-niet")

    def test_zonder_tenant_stopt(self) -> None:
        with self.assertRaises(CommandError):
            call_command("import_catalogus", str(self.bestand))

    def test_ongeldige_json_stopt_met_nette_melding(self) -> None:
        self.bestand.write_text("{kapot", encoding="utf-8")
        with self.assertRaisesMessage(CommandError, "is geen geldige JSON"):
            self._draai()

    def test_fout_in_de_catalogus_wordt_een_command_error(self) -> None:
        kapot = json.loads(json.dumps(CATALOGUS))
        kapot["producten"][0]["btw"] = "super"
        self.bestand.write_text(json.dumps(kapot), encoding="utf-8")
        with self.assertRaisesMessage(
            CommandError, "Import gestopt, niets opgeslagen: Onbekende btw-categorie"
        ):
            self._draai("--apply")
        self.assertFalse(
            Product.objects.filter(tenant=self.tenant, sku__startswith="BOOT").exists()
        )
