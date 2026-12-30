"""Tafel en afhaal betaald op een CCV-terminal dragen de juiste betaalwijze (CCV_6b)."""

from __future__ import annotations

from kassa.tests_pin_landen_gelijk import LandenGelijkAanMollieTests
from payments.pin_attempt import Verdict


class TafelEnAfhaalBetaalwijzeTests(LandenGelijkAanMollieTests):
    # De vergelijkende tests van de basisklasse draaien in hun eigen bestand.
    test_elke_soort_en_elke_uitspraak_eindigt_gelijk = None  # type: ignore[assignment]
    test_de_eindstand_is_niet_leeg = None  # type: ignore[assignment]

    def betaald(self, soort: str, aanbieder: str) -> dict[str, object]:
        order, payment, tafel = self.start(soort, aanbieder)
        self.land(aanbieder, payment, Verdict.PAID)
        return self.eindstand(order, payment, tafel)

    def test_tafel_betaald_op_een_ccv_terminal_wordt_ccv(self) -> None:
        stand = self.betaald("tafel", "ccv")

        self.assertEqual((stand["betaalwijze"], stand["bestelling"]), ("ccv", "completed"))
        self.assertIs(stand["tafel_vrij"], True)

    def test_tafel_betaald_op_een_mollie_terminal_blijft_mollie(self) -> None:
        self.assertEqual(self.betaald("tafel", "mollie")["betaalwijze"], "mollie")

    def test_tafel_met_een_mislukte_ccv_pin_houdt_zijn_betaalwijze(self) -> None:
        order, payment, tafel = self.start("tafel", "ccv")
        self.land("ccv", payment, Verdict.FAILED)

        self.assertEqual(self.eindstand(order, payment, tafel)["betaalwijze"], "not_paid")

    def test_afhaal_betaald_op_ccv_houdt_zijn_betaalwijze_en_leest_als_betaald(self) -> None:
        """De betaling beslist, niet de bestelling: "cod" blijft staan, zoals bij Mollie."""
        order, payment, _tafel = self.start("afhaal", "ccv")
        self.land("ccv", payment, Verdict.PAID)

        order.refresh_from_db()
        self.assertEqual((order.payment_method, order.status), ("cod", "completed"))
        self.assertIs(order.is_paid, True)
