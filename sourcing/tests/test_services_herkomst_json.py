"""Bestandsfouten zijn beheerbare invoerfouten vóór herkomstmutaties."""

from __future__ import annotations

from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import CommandError, call_command

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from sourcing.services.herkomst_vulling import laad


class HerkomstJsonTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "invoer.json"

    def test_file_and_root_errors_are_command_errors_without_writes(self) -> None:
        cases = [
            None,
            b"\xff",
            b"{",
            b"[]",
            b"null",
            b"{}",
            b'{"leveranciers":{}}',
            b'{"leveranciers":[],"_uitleg":null}',
            b'{"leveranciers":[],"extra":true}',
            b'{"leveranciers":[],"leveranciers":[]}',
            b'{"leveranciers":[],"_uitleg":NaN}',
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                if raw is not None:
                    self.path.write_bytes(raw)
                with self.assertRaises(CommandError):
                    call_command(
                        "vul_herkomst",
                        tenant=self.tenant.slug,
                        bestand=str(self.path),
                        stdout=StringIO(),
                    )
                self.assertFalse(ActivityLog.objects.filter(tenant=self.tenant).exists())

    def test_laad_accepts_empty_list_and_text_metadata(self) -> None:
        self.path.write_text('{"leveranciers":[],"_uitleg":"Eigen voorbeeld"}')
        self.assertEqual(laad(self.path), [])
