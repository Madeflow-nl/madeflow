"""RetourAanmeldenSerializer: buitendeur van de retour-aanmelding (COMMIT_25a)."""

from __future__ import annotations

from django.test import SimpleTestCase

from api.serializers.webshop_retour import RetourAanmeldenSerializer


class RetourAanmeldenSerializerTests(SimpleTestCase):
    def test_geldig(self) -> None:
        s = RetourAanmeldenSerializer(
            data={"regels": [{"orderregel_id": 4, "aantal": 2}], "reden": " Kapot "}
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["reden"], "Kapot")
        self.assertEqual(s.validated_data["code"], "")

    def test_reden_optioneel(self) -> None:
        for data in (
            {"regels": [{"orderregel_id": 4, "aantal": 1}]},
            {"regels": [{"orderregel_id": 4, "aantal": 1}], "reden": ""},
        ):
            with self.subTest(data=data):
                serializer = RetourAanmeldenSerializer(data=data)
                self.assertTrue(serializer.is_valid(), serializer.errors)
                self.assertEqual(serializer.validated_data["reden"], "")

    def test_ongeldig(self) -> None:
        for data in (
            {"regels": [], "reden": "x"},
            {"regels": [{"orderregel_id": 4, "aantal": 0}], "reden": "x"},
            {"regels": [{"orderregel_id": 0, "aantal": 1}], "reden": "x"},
            {
                "regels": [{"orderregel_id": 4, "aantal": 1}, {"orderregel_id": 4, "aantal": 1}],
                "reden": "x",
            },
            {"regels": [{"orderregel_id": 4, "aantal": 1}], "reden": "x" * 1001},
        ):
            with self.subTest(data=data):
                self.assertFalse(RetourAanmeldenSerializer(data=data).is_valid())


class RetourRegelSerializerTests(SimpleTestCase):
    def test_grenzen(self) -> None:
        from api.serializers.webshop_retour import RetourRegelSerializer

        self.assertTrue(RetourRegelSerializer(data={"orderregel_id": 1, "aantal": 999}).is_valid())
        for data in ({"orderregel_id": 1, "aantal": 1000}, {"orderregel_id": 1}, {"aantal": 1}):
            with self.subTest(data=data):
                self.assertFalse(RetourRegelSerializer(data=data).is_valid())
