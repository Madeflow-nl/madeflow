"""Golden cases voor pakbon-normalisatie (pakbon-intake hardening C3).

De echte probleemgevallen uit de feedback van de bakker worden hier vaste regressietests:
aantallen in de naam, eieren als stuks, bio-woorden, vermenigvuldiging en
document-niveau bio. Conservatief: alleen lege velden vullen, bio alleen aan,
dubbelzinnig -> ``zeker=False`` (niet gokken).
"""

from __future__ import annotations

from typing import Any

from core.test_base import MadeFlowTestCase
from sourcing.services.pakbon_extract import PakbonRegel
from sourcing.services.pakbon_normalize import normaliseer_regel


def _regel(naam: str, **kw: Any) -> PakbonRegel:
    base: dict[str, Any] = {
        "ruwe_naam": naam,
        "hoeveelheid": None,
        "eenheid": "",
        "is_organic": False,
        "zeker": True,
        "inhoud_per_stuk": None,
        "inhoud_eenheid": "",
        "prijs": None,
        "prijs_soort": "",
    }
    base.update(kw)
    return PakbonRegel(**base)


class NormaliseerRegelTests(MadeFlowTestCase):
    def test_inhoud_uit_naam_tarwebloem(self) -> None:
        regel = normaliseer_regel(_regel("Tarwebloem BIO 25kg"))

        self.assertEqual(regel.ruwe_naam, "Tarwebloem")
        self.assertTrue(regel.is_organic)
        self.assertEqual(regel.inhoud_per_stuk, 25.0)
        self.assertEqual(regel.inhoud_eenheid, "kg")
        self.assertTrue(regel.zeker)

    def test_eieren_blijven_stuks(self) -> None:
        regel = normaliseer_regel(_regel("Eieren BIO 30 st"))

        self.assertEqual(regel.ruwe_naam, "Eieren")
        self.assertTrue(regel.is_organic)
        self.assertEqual(regel.hoeveelheid, 30.0)
        self.assertEqual(regel.eenheid, "stuks")
        self.assertTrue(regel.zeker)

    def test_multiplier_met_gevuld_veld_blijft_zeker(self) -> None:
        # Prompt v2 leest de A apart uit ('6x1 ltr' -> stuks_per_colli 6), dus is de naam
        # niet langer dubbelzinnig en mag de maat eruit.
        regel = normaliseer_regel(
            _regel("Haverdrank Barista 6 x 1 ltr", stuks_per_colli=6.0, inhoud_per_stuk=1.0)
        )

        self.assertTrue(regel.zeker)
        self.assertEqual(regel.ruwe_naam, "Haverdrank Barista")
        self.assertEqual(regel.stuks_per_colli, 6.0)

    def test_multiplier_zonder_gevuld_veld_blijft_het_vangnet(self) -> None:
        # Regressie: leest het model de A niet, dan blijft de regel onzeker in plaats van
        # dat er een getal gegokt wordt.
        regel = normaliseer_regel(_regel("Haverdrank Barista 6 x 1 ltr"))

        self.assertFalse(regel.zeker)

    def test_dubbel_getal_wordt_onzeker(self) -> None:
        regel = normaliseer_regel(_regel("12 BIO EIEREN 30 ST"))

        self.assertEqual(regel.hoeveelheid, 30.0)
        self.assertEqual(regel.eenheid, "stuks")
        self.assertTrue(regel.is_organic)
        self.assertFalse(regel.zeker)
        self.assertIn("12", regel.ruwe_naam)

    def test_vermenigvuldiging_wordt_niet_gegokt(self) -> None:
        regel = normaliseer_regel(_regel("Eieren 6 x 10 st"))

        self.assertFalse(regel.zeker)
        self.assertIsNone(regel.hoeveelheid)

    def test_demeter_is_bio(self) -> None:
        regel = normaliseer_regel(_regel("Roomboter Demeter"))

        self.assertTrue(regel.is_organic)
        self.assertNotIn("demeter", regel.ruwe_naam.lower())

    def test_eko_en_skal_zijn_bio(self) -> None:
        for term in ("EKO", "SKAL"):
            regel = normaliseer_regel(_regel(f"Volkorenmeel {term}"))

            self.assertTrue(regel.is_organic, term)
            self.assertEqual(regel.ruwe_naam, "Volkorenmeel")

    def test_document_bio_zet_regel_op_bio(self) -> None:
        regel = normaliseer_regel(_regel("Tarwebloem"), document_bio=True)

        self.assertTrue(regel.is_organic)

    def test_bio_true_blijft_true_zonder_woord(self) -> None:
        regel = normaliseer_regel(_regel("Tarwebloem", is_organic=True), document_bio=False)

        self.assertTrue(regel.is_organic)

    def test_vult_bestaande_hoeveelheid_niet_over(self) -> None:
        regel = normaliseer_regel(_regel("Bloem 25kg", hoeveelheid=5.0, eenheid="zak"))

        self.assertEqual(regel.hoeveelheid, 5.0)
        self.assertEqual(regel.eenheid, "zak")
        self.assertEqual(regel.inhoud_per_stuk, 25.0)

    def test_schone_naam_blijft_gelijk(self) -> None:
        regel = normaliseer_regel(_regel("Tarwebloem", hoeveelheid=10.0, eenheid="kg"))

        self.assertEqual(regel.ruwe_naam, "Tarwebloem")
        self.assertEqual(regel.hoeveelheid, 10.0)
        self.assertFalse(regel.is_organic)
        self.assertTrue(regel.zeker)
