"""Tests voor de korte tafelnamen in de smalle balk met open tafels."""

from __future__ import annotations

from django.test import SimpleTestCase

from kassa.services.tafel_kortenaam import korte_tafelnamen, met_korte_namen


class KorteTafelnaamTests(SimpleTestCase):
    def test_tafel_met_nummer_wordt_het_nummer(self) -> None:
        self.assertEqual(korte_tafelnamen(["Tafel 2"]), {"Tafel 2": "2"})

    def test_ander_woord_wordt_eerste_letter_plus_nummer(self) -> None:
        self.assertEqual(korte_tafelnamen(["Terras 1"]), {"Terras 1": "T1"})

    def test_botsing_krijgt_twee_letters(self) -> None:
        self.assertEqual(
            korte_tafelnamen(["Terras 1", "Tuin 1"]),
            {"Terras 1": "Te1", "Tuin 1": "Tu1"},
        )

    def test_tafel_botst_met_een_los_nummer_niet(self) -> None:
        """ "Tafel 2" en "Terras 2" mogen naast elkaar: "2" en "T2"."""
        self.assertEqual(
            korte_tafelnamen(["Tafel 2", "Terras 2"]),
            {"Tafel 2": "2", "Terras 2": "T2"},
        )

    def test_blijvende_botsing_valt_terug_op_de_volle_naam(self) -> None:
        self.assertEqual(
            korte_tafelnamen(["Terras 1", "Terrasje 1"]),
            {"Terras 1": "Terras 1", "Terrasje 1": "Terrasje 1"},
        )

    def test_naam_zonder_nummer_wordt_drie_tekens(self) -> None:
        self.assertEqual(
            korte_tafelnamen(["Bar", "Vensterbank"]), {"Bar": "Bar", "Vensterbank": "Ven"}
        )

    def test_hoofdletters_en_accenten_zijn_veilig(self) -> None:
        self.assertEqual(korte_tafelnamen(["éénpersoons 4"]), {"éénpersoons 4": "É4"})

    def test_lege_naam_geeft_nooit_een_lege_korte_naam(self) -> None:
        self.assertEqual(korte_tafelnamen([""]), {"": "?"})

    def test_dubbele_invoer_krijgt_dezelfde_korte_naam(self) -> None:
        self.assertEqual(korte_tafelnamen(["Tafel 3", "Tafel 3"]), {"Tafel 3": "3"})


class MetKorteNamenTests(SimpleTestCase):
    def test_elke_tafelstaat_krijgt_kort_over_de_hele_zaal(self) -> None:
        staten = [{"naam": "Terras 1", "bezet": True}, {"naam": "Tuin 1", "bezet": False}]

        met_korte_namen(staten)

        self.assertEqual([s["kort"] for s in staten], ["Te1", "Tu1"])
