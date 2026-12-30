"""De weergave-keuze aan de buitendeur (ADR-0002): alleen hoeveel keer het recept, 1 t/m 9999."""

from __future__ import annotations

from django.test import SimpleTestCase

from recipes.serializers.weergave import WeergaveSerializer
from recipes.services.rekenblad_weergave import Weergave


class WeergaveSerializerTests(SimpleTestCase):
    def test_standaard_een_keer(self) -> None:
        serializer = WeergaveSerializer(data={})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.weergave(), Weergave())

    def test_keer(self) -> None:
        serializer = WeergaveSerializer(data={"keer": "20"})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.weergave(), Weergave(keer=20))

    def test_buiten_de_grenzen_of_een_oude_keuze(self) -> None:
        for data in (
            {"keer": 0},
            {"keer": 10000},
            {"keer": "1.5"},
            {"keer": "abc"},
            {"stuk": 20},
            {"keer": 2, "product": 7},
        ):
            with self.subTest(data=data):
                self.assertFalse(WeergaveSerializer(data=data).is_valid())
