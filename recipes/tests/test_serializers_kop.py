"""Serializers van de lijst voor wat niets rekent (plan oude invoer weg, O1): weekwater, volgorde,
de kop en zijn bereidingsstappen."""

from __future__ import annotations

from django.test import SimpleTestCase

from recipes.serializers.wijziging import (
    KopSerializer,
    StapSerializer,
    WijzigingenSerializer,
    WijzigingSerializer,
)


class KenmerkSerializerTests(SimpleTestCase):
    def test_weekwater_en_volgorde_in_de_lijst(self) -> None:
        for data, geldig in (
            ({"veld": "weekwater", "sleutel": "5", "waarde": 1}, True),
            ({"veld": "weekwater", "sleutel": "5", "waarde": 2}, False),
            ({"veld": "volgorde", "sleutel": "5", "waarde": 3}, True),
            ({"veld": "volgorde", "sleutel": "5", "waarde": "1.5"}, False),
            ({"veld": "volgorde", "sleutel": "5", "waarde": 3, "kind": 7}, True),
            # Sinds koude blik 69e148947 (H1): ook op een nieuwe kindregel (de service zoekt hem op).
            ({"veld": "volgorde", "sleutel": "nieuw-1", "waarde": 3, "kind": 7}, True),
            ({"veld": "volgorde", "sleutel": "x-1", "waarde": 3, "kind": 7}, False),
            ({"veld": "regel", "sleutel": "5", "waarde": 3, "eenheid": "g", "kind": 7}, False),
            ({"veld": "wissel", "sleutel": "5", "ingredient": 9}, True),
            ({"veld": "wissel", "sleutel": "5", "ingredient": 9, "kind": 7}, True),
            ({"veld": "wissel", "sleutel": "5"}, False),
            ({"veld": "weekwater", "sleutel": "5", "waarde": 1, "ingredient": 9}, False),
        ):
            with self.subTest(data=data):
                self.assertEqual(WijzigingSerializer(data=data).is_valid(), geldig)

    def test_kop_is_een_gesloten_lijst(self) -> None:
        self.assertTrue(
            WijzigingenSerializer(data={"wijzigingen": [], "kop": {"naam": "X"}}).is_valid()
        )
        self.assertFalse(KopSerializer(data={"naam": "X", "final_weight": 3}).is_valid())
        self.assertFalse(KopSerializer(data={"naam": "  "}).is_valid())
        self.assertFalse(KopSerializer(data={"uitgang": "weg"}).is_valid())

    def test_stap(self) -> None:
        self.assertTrue(
            StapSerializer(data={"instruction": "Kneden", "duration_minutes": 10}).is_valid()
        )
        self.assertFalse(StapSerializer(data={"instruction": "x", "temperature": 900}).is_valid())
