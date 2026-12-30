"""Tests voor de buitendeur van de balierekening."""

from __future__ import annotations

from uuid import uuid4

from django.test import SimpleTestCase

from kassa.serializers_balie import BalieOpenSerializer, BalieTeruggeefSerializer


class BalieSerializerTests(SimpleTestCase):
    def test_open_vraagt_regels_en_sleutel(self) -> None:
        goed = {"lines": [{"product_id": 1}], "idempotency_key": str(uuid4())}

        self.assertTrue(BalieOpenSerializer(data=goed).is_valid())
        self.assertFalse(BalieOpenSerializer(data={**goed, "lines": []}).is_valid())

    def test_teruggeven_weigert_een_negatief_bedrag(self) -> None:
        self.assertTrue(BalieTeruggeefSerializer(data={"table_id": 1, "bedrag": "0"}).is_valid())
        self.assertFalse(BalieTeruggeefSerializer(data={"table_id": 1, "bedrag": "-1"}).is_valid())
