"""Tests voor de MassabalansArchiveerSerializer (de 'archiveer nu'-buitendeur).

Fail-closed periode-validatie: beide datums verplicht, einddatum niet vóór begindatum.
"""

from __future__ import annotations

from django.test import SimpleTestCase

from sourcing.serializers import MassabalansArchiveerSerializer


class MassabalansArchiveerSerializerTests(SimpleTestCase):
    def test_geldige_periode_ok(self) -> None:
        s = MassabalansArchiveerSerializer(
            data={"periode_start": "2026-05-01", "periode_end": "2026-05-31"}
        )
        self.assertTrue(s.is_valid())

    def test_omgekeerde_periode_400(self) -> None:
        s = MassabalansArchiveerSerializer(
            data={"periode_start": "2026-05-31", "periode_end": "2026-05-01"}
        )
        self.assertFalse(s.is_valid())
        self.assertIn("periode_end", s.errors)

    def test_lege_periode_400(self) -> None:
        s = MassabalansArchiveerSerializer(data={})
        self.assertFalse(s.is_valid())
