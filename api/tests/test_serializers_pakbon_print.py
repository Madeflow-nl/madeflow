"""Contracttests voor de querystring-serializer van het pakbon-print-dag-endpoint."""

from __future__ import annotations

from datetime import date, timedelta

from django.test import SimpleTestCase

from api.serializers.pakbon_print import DATUM_VENSTER_DAGEN, PakbonPrintDagQuerySerializer
from core.test_base import FrozenTimeMixin


class PakbonPrintDagQuerySerializerTests(FrozenTimeMixin, SimpleTestCase):
    VANDAAG = date(2026, 5, 6)  # FrozenTimeMixin.FIXED_NOW

    def _valid(self, data: dict[str, str]) -> PakbonPrintDagQuerySerializer:
        serializer = PakbonPrintDagQuerySerializer(data=data)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        return serializer

    def test_zonder_datum_is_vandaag_in_lokale_tijd(self) -> None:
        serializer = self._valid({})

        self.assertEqual(serializer.gevraagde_datum(), self.VANDAAG)

    def test_datum_binnen_het_venster_wordt_geaccepteerd(self) -> None:
        for offset in (-DATUM_VENSTER_DAGEN, -1, 0, 1, DATUM_VENSTER_DAGEN):
            datum = self.VANDAAG + timedelta(days=offset)
            with self.subTest(offset=offset):
                serializer = self._valid({"datum": datum.isoformat()})
                self.assertEqual(serializer.gevraagde_datum(), datum)

    def test_datum_buiten_het_venster_geeft_nette_fout(self) -> None:
        for offset in (-DATUM_VENSTER_DAGEN - 1, DATUM_VENSTER_DAGEN + 1, 365):
            datum = self.VANDAAG + timedelta(days=offset)
            with self.subTest(offset=offset):
                serializer = PakbonPrintDagQuerySerializer(data={"datum": datum.isoformat()})
                self.assertFalse(serializer.is_valid())
                self.assertIn("datum", serializer.errors)
                self.assertIn("2026-04-29 en 2026-05-13", str(serializer.errors["datum"][0]))

    def test_onleesbare_datum_geeft_400_fout(self) -> None:
        for waarde in ("morgen", "2026-13-01", "06-05-2026", ""):
            with self.subTest(waarde=waarde):
                serializer = PakbonPrintDagQuerySerializer(data={"datum": waarde})
                self.assertFalse(serializer.is_valid())
                self.assertIn("datum", serializer.errors)

    def test_onbekende_parameters_worden_genegeerd(self) -> None:
        serializer = self._valid({"format": "pdf", "datum": "2026-05-07"})

        self.assertEqual(serializer.gevraagde_datum(), date(2026, 5, 7))
