"""Buitendeur van de herroepknop (herroepingsknop COMMIT_04)."""

from __future__ import annotations

from django.test import SimpleTestCase

from api.serializers.webshop_herroeping import (
    HerroepingBevestigenSerializer,
    HerroepingOpzoekenSerializer,
    HerroepingRegelSerializer,
)


class HerroepingOpzoekenSerializerTests(SimpleTestCase):
    def test_geldig(self) -> None:
        s = HerroepingOpzoekenSerializer(
            data={"naam": " Klant ", "email": "k@k.nl", "bestelnummer": " KRS-2026-0001 "}
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["bestelnummer"], "KRS-2026-0001")
        self.assertEqual(s.validated_data["turnstile_token"], "")

    def test_verplichte_velden_en_geldig_adres(self) -> None:
        self.assertFalse(HerroepingOpzoekenSerializer(data={}).is_valid())
        s = HerroepingOpzoekenSerializer(
            data={"naam": "K", "email": "geen-adres", "bestelnummer": "1"}
        )
        self.assertFalse(s.is_valid())
        self.assertIn("email", s.errors)


class HerroepingBevestigenSerializerTests(SimpleTestCase):
    def test_regels_of_hele_bestelling(self) -> None:
        self.assertTrue(
            HerroepingBevestigenSerializer(
                data={"sleutel": "x", "hele_bestelling": True}
            ).is_valid()
        )
        self.assertTrue(
            HerroepingBevestigenSerializer(
                data={"sleutel": "x", "regels": [{"orderregel_id": 1, "aantal": 1}]}
            ).is_valid()
        )
        self.assertFalse(HerroepingBevestigenSerializer(data={"sleutel": "x"}).is_valid())

    def test_elke_regel_een_keer_en_aantal_positief(self) -> None:
        dubbel = [{"orderregel_id": 1, "aantal": 1}, {"orderregel_id": 1, "aantal": 2}]
        self.assertFalse(
            HerroepingBevestigenSerializer(data={"sleutel": "x", "regels": dubbel}).is_valid()
        )
        nul = [{"orderregel_id": 1, "aantal": 0}]
        self.assertFalse(
            HerroepingBevestigenSerializer(data={"sleutel": "x", "regels": nul}).is_valid()
        )

    def test_toelichting_max_1000(self) -> None:
        s = HerroepingBevestigenSerializer(
            data={"sleutel": "x", "hele_bestelling": True, "toelichting": "a" * 1001}
        )
        self.assertFalse(s.is_valid())


class HerroepingRegelSerializerTests(SimpleTestCase):
    def test_id_en_aantal_positief(self) -> None:
        self.assertTrue(
            HerroepingRegelSerializer(data={"orderregel_id": 1, "aantal": 2}).is_valid()
        )
        self.assertFalse(
            HerroepingRegelSerializer(data={"orderregel_id": 0, "aantal": 1}).is_valid()
        )
        self.assertFalse(
            HerroepingRegelSerializer(data={"orderregel_id": 1, "aantal": 0}).is_valid()
        )
