"""Regel "leeg vel" (besluit productowner 10 dec 2026, "1a"): een leeg recept neemt de lijst als eindstand
(``recept_leeg_vel``) en wordt met meel een procentdeeg (``stuk.naar_procent``)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.test_base import TwoTenantTestCase
from recipes.constants import Rekenwijze
from recipes.services.calc.pas_toe.stuk import naar_procent
from recipes.services.calc.pas_toe.vorm import KoppelVorm, RegelVorm, Vorm

D = Decimal


def _vorm(**extra: Any) -> Vorm:
    basis: dict[str, Any] = {
        "recept_id": 1,
        "tenant_id": 1,
        "rekenwijze": Rekenwijze.GRAM,
        "regels": (
            RegelVorm(sleutel=1, ingredient_id=1, getal=D("1000"), is_flour=True),
            RegelVorm(sleutel=2, ingredient_id=2, getal=D("650"), is_flour=False),
        ),
        "koppels": (
            KoppelVorm(sleutel=3, kind_id=9, rol="voorbereiding", rekenwijze="gram", getal=D(120)),
        ),
        "batch_g": D("1770"),
        "stuk": None,
        "aantal": 1,
        "productieverlies": None,
        "bakverlies": None,
        "standaardverlies": (D(0), D(0)),
        "per_batch": False,
    }
    return Vorm(**(basis | extra))


class NaarProcentTests(TwoTenantTestCase):
    def test_Leeg_vel(self) -> None:
        """Met meel: een procentdeeg, de grammen en de batch blijven; het koppel ook een %."""
        uit = naar_procent(_vorm())
        self.assertEqual(uit.rekenwijze, Rekenwijze.PCT)
        self.assertEqual([r.getal for r in uit.regels], [D("100"), D("65")])
        self.assertEqual((uit.koppels[0].rekenwijze, uit.koppels[0].getal), ("pct", D("12")))
        self.assertEqual(uit.batch_g, D("1770"))

    def test_leeg_vel_zonder_meel_blijft_gram(self) -> None:
        zonder = _vorm(
            regels=(RegelVorm(sleutel=2, ingredient_id=2, getal=D("650"), is_flour=False),)
        )
        self.assertEqual(naar_procent(zonder), zonder)
