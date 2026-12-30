"""Contracttests voor de querystring-serializer van het productielijst-print-endpoint."""

from __future__ import annotations

from datetime import date, timedelta

from django.test import SimpleTestCase

from api.serializers.pakbon_print import DATUM_VENSTER_DAGEN
from api.serializers.productielijst_print import (
    MAX_DAGEN,
    ProductielijstPrintQuerySerializer,
)
from core.test_base import FrozenTimeMixin


class ProductielijstPrintQuerySerializerTests(FrozenTimeMixin, SimpleTestCase):
    VANDAAG = date(2026, 5, 6)  # FrozenTimeMixin.FIXED_NOW

    def _valid(self, data: dict[str, str]) -> ProductielijstPrintQuerySerializer:
        serializer = ProductielijstPrintQuerySerializer(data=data)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        return serializer

    def test_zonder_parameters_is_het_vandaag_en_morgen(self) -> None:
        serializer = self._valid({})

        self.assertEqual(serializer.periode(), (self.VANDAAG, self.VANDAAG + timedelta(days=1)))

    def test_dagen_bepaalt_de_laatste_dag(self) -> None:
        for dagen in (1, 2, MAX_DAGEN):
            with self.subTest(dagen=dagen):
                serializer = self._valid({"dagen": str(dagen)})

                self.assertEqual(
                    serializer.periode(),
                    (self.VANDAAG, self.VANDAAG + timedelta(days=dagen - 1)),
                )

    def test_start_binnen_het_venster_wordt_geaccepteerd(self) -> None:
        for offset in (-DATUM_VENSTER_DAGEN, 0, DATUM_VENSTER_DAGEN):
            start = self.VANDAAG + timedelta(days=offset)
            with self.subTest(offset=offset):
                serializer = self._valid({"start": start.isoformat(), "dagen": "1"})

                self.assertEqual(serializer.periode(), (start, start))

    def test_start_buiten_het_venster_wordt_geweigerd_met_een_nederlandse_zin(self) -> None:
        for offset in (-DATUM_VENSTER_DAGEN - 1, DATUM_VENSTER_DAGEN + 1):
            start = self.VANDAAG + timedelta(days=offset)
            with self.subTest(offset=offset):
                serializer = ProductielijstPrintQuerySerializer(data={"start": start.isoformat()})

                self.assertFalse(serializer.is_valid())
                self.assertIn("De datum moet tussen", str(serializer.errors["start"][0]))

    def test_onleesbare_start_en_dagen_buiten_bereik_worden_geweigerd(self) -> None:
        for data, veld in (
            ({"start": "morgen"}, "start"),
            ({"dagen": "0"}, "dagen"),
            ({"dagen": str(MAX_DAGEN + 1)}, "dagen"),
            ({"dagen": "twee"}, "dagen"),
        ):
            with self.subTest(data=data):
                serializer = ProductielijstPrintQuerySerializer(data=data)

                self.assertFalse(serializer.is_valid())
                self.assertIn(veld, serializer.errors)
