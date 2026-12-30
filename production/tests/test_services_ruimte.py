"""De uitlegzin bij de Ruimte-badge, per bindende laag."""

from __future__ import annotations

from django.test import SimpleTestCase

from production.services.ruimte import ruimte_uitleg
from products.services.availability import AvailabilityInfo


def _info(kind: str, capacity: int, ordered: int) -> AvailabilityInfo:
    available = max(0, capacity - ordered)
    return AvailabilityInfo(
        capacity=capacity,
        ordered=ordered,
        available=available,
        low_stock=False,
        is_sold_out=available == 0,
        binding_kind=kind,
    )


class RuimteUitlegTests(SimpleTestCase):
    def test_geen_limiet(self) -> None:
        self.assertEqual(ruimte_uitleg(None), (0, None))

    def test_boven_de_daglimiet(self) -> None:
        self.assertEqual(
            ruimte_uitleg(_info("day", 40, 42)),
            (
                2,
                "Je bakt 42 en je daglimiet is 40: 2 boven je limiet. De webshop verkoopt niets meer.",
            ),
        )

    def test_precies_vol(self) -> None:
        boven, zin = ruimte_uitleg(_info("week", 200, 200))
        self.assertEqual(boven, 0)
        self.assertEqual(
            zin, "Vol: je weeklimiet van 200 is bereikt. De webshop verkoopt niets meer."
        )

    def test_nog_ruimte(self) -> None:
        self.assertEqual(
            ruimte_uitleg(_info("period", 50, 42)),
            (0, "De webshop kan nog 8 verkopen; dat komt uit je periodelimiet."),
        )

    def test_deegpot_is_op(self) -> None:
        boven, zin = ruimte_uitleg(_info("pool", 30, 33))
        self.assertEqual(boven, 3)
        self.assertEqual(
            zin, "Je deegpot is op: 3 meer dan erin past. De webshop verkoopt niets meer."
        )
