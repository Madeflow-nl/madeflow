"""Unit-tests voor CapacityError en capacity_problems_payload (pure logica)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase

from orders.services.capacity_error import (
    CapacityError,
    CapacityProblem,
    bakker_tekst,
    capacity_problems_payload,
    klant_problemen,
    klant_tekst,
)

DAY = date(2026, 4, 15)


class CapacityErrorTests(SimpleTestCase):
    """str()-contract en de JSON-payload van de gestructureerde weigering."""

    def _problem(self, available: int = 4, requested: int = 6) -> CapacityProblem:
        return CapacityProblem(
            product_id=7,
            product_name="Rozijnenbrood",
            requested=requested,
            available=available,
            fulfilment_date=DAY,
        )

    def test_default_message_is_create_format(self) -> None:
        err = CapacityError([self._problem()])
        self.assertEqual(
            str(err),
            "Bestelling niet mogelijk: Rozijnenbrood - nog 4 beschikbaar (gevraagd: 6).",
        )

    def test_sold_out_fragment_at_zero(self) -> None:
        err = CapacityError([self._problem(available=0)])
        self.assertEqual(str(err), "Bestelling niet mogelijk: Rozijnenbrood - uitverkocht.")

    def test_custom_message_wins(self) -> None:
        err = CapacityError([self._problem()], message="Wijziging niet mogelijk: X.")
        self.assertEqual(str(err), "Wijziging niet mogelijk: X.")
        self.assertEqual(len(err.problems), 1)

    def test_capacity_problems_payload_shape(self) -> None:
        payload = capacity_problems_payload([self._problem()])
        self.assertEqual(
            payload,
            [
                {
                    "product_id": 7,
                    "product_name": "Rozijnenbrood",
                    "requested": 6,
                    "available": 4,
                    "fulfilment_date": "2026-04-15",
                    # Sinds de deegpot: leeg bij een gewoon product-tekort, de
                    # naam van de bak bij een tekort dat aan de pot hangt.
                    "pool_name": None,
                }
            ],
        )


class KlantZietNooitDeegTests(SimpleTestCase):
    """Klant krijgt nooit een deegmelding; de bakker ziet de pot wel (bakker_tekst)."""

    def _pot(self, *namen: str) -> CapacityProblem:
        return CapacityProblem(
            product_id=7,
            product_name="Desembrood",
            requested=12,
            available=0,
            fulfilment_date=DAY,
            pool_name="Wit basisdeeg",
            pool_id=3,
            pool_available_kilos=Decimal("10.0"),
            pool_requested_kilos=Decimal("12.0"),
            pool_product_names=namen,
        )

    def test_klantzin_noemt_de_producten(self) -> None:
        err = CapacityError([self._pot("Desembrood", "Pistolet")])
        self.assertEqual(
            str(err),
            "Bestelling niet mogelijk: Desembrood en Pistolet - uitverkocht bij deze "
            "aantallen, minder kan wel.",
        )

    def test_zonder_productnamen_valt_terug_op_het_ankerproduct(self) -> None:
        err = CapacityError([self._pot()])
        self.assertIn("Desembrood - uitverkocht bij deze aantallen", str(err))

    def test_klantzin_lekt_geen_pot_of_kilos(self) -> None:
        tekst = str(CapacityError([self._pot("Desembrood", "Pistolet")]))
        for verboden in ("Wit basisdeeg", "deeg", "kg"):
            self.assertNotIn(verboden, tekst)

    def test_bakkerzin_noemt_pot_en_kilos(self) -> None:
        err = CapacityError([self._pot("Desembrood", "Pistolet")])
        self.assertEqual(
            bakker_tekst(err),
            "Bestelling niet mogelijk: Wit basisdeeg - niet genoeg deeg voor deze "
            "combinatie (nog 10.0 kg, gevraagd: 12.0 kg).",
        )

    def test_zonder_pot_zijn_klant_en_bakkerzin_gelijk(self) -> None:
        err = CapacityError([CapacityProblem(7, "Rozijnenbrood", 6, 0, DAY)])
        self.assertEqual(bakker_tekst(err), str(err))

    def test_bakker_tekst_van_een_gewone_fout_is_de_fout(self) -> None:
        self.assertEqual(bakker_tekst(ValueError("Dicht.")), "Dicht.")


class KlantProblemenTests(SimpleTestCase):
    """Een pot-tekort waarvan elk product zelf op is, zegt de klant niets extra's."""

    def _pot(self) -> CapacityProblem:
        return CapacityProblem(
            7, "Desembrood", 2, 0, DAY, pool_name="Wit", pool_id=3, pool_product_ids=(7, 8)
        )

    def test_alle_potproducten_zelf_op_pot_valt_weg(self) -> None:
        op7 = CapacityProblem(7, "Desembrood", 1, 0, DAY)
        op8 = CapacityProblem(8, "Pistolet", 1, 0, DAY)
        self.assertEqual(klant_problemen([self._pot(), op7, op8]), [op7, op8])
        err = CapacityError([self._pot(), op7, op8])
        self.assertNotIn("minder kan wel", str(err))
        self.assertIn("Wit", bakker_tekst(err))

    def test_een_product_nog_deels_pot_blijft(self) -> None:
        op7 = CapacityProblem(7, "Desembrood", 1, 0, DAY)
        deels8 = CapacityProblem(8, "Pistolet", 3, 1, DAY)
        problemen = [self._pot(), op7, deels8]
        self.assertEqual(klant_problemen(problemen), problemen)


class ToonTekstTests(SimpleTestCase):
    """``klant_tekst`` toont de klantzin; een andere fout blijft ``str(exc)``."""

    def test_klant_tekst_is_de_klantzin_en_laat_andere_fouten_ongemoeid(self) -> None:
        problem = CapacityProblem(
            product_id=7,
            product_name="Rozijnenbrood",
            requested=6,
            available=0,
            fulfilment_date=DAY,
        )
        self.assertEqual(
            klant_tekst(CapacityError([problem])),
            "Bestelling niet mogelijk: Rozijnenbrood - uitverkocht.",
        )
        self.assertEqual(klant_tekst(ValueError("anders")), "anders")
