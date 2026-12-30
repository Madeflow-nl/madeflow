"""Tests voor `coupures_naar_euro`: de optelling van de la, in hele centen."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from kassa.services.kastelling_bedragen import coupures_naar_euro


class CoupuresNaarEuroTests(MadeFlowTestCase):
    def test_de_kleinste_munten_tellen_exact_op(self) -> None:
        """Drie keer vijf cent is vijftien cent; in floats zou dat kunnen schuiven."""
        self.assertEqual(coupures_naar_euro({"5": 3}), Decimal("0.15"))

    def test_lege_telling_is_nul(self) -> None:
        self.assertEqual(coupures_naar_euro({}), Decimal("0.00"))

    def test_een_volle_la_telt_op_tot_het_verwachte_bedrag(self) -> None:
        coupures = {"5000": 3, "2000": 5, "1000": 4, "100": 7, "20": 4, "1": 3}

        self.assertEqual(coupures_naar_euro(coupures), Decimal("297.83"))
