"""Een vaste bestelling valt niet op een extra open dag (docs/features/extra-openingsdag.md).

`_ExtraInOrderBase`: klok wo 6 mei 2026; afhaalpunt van de bestellingen = `self.location`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from orders.models import PickupLocation
from recurring_orders.services.create import ScheduleValidationError
from recurring_orders.services.eerste_dag import fout_eerste_dag, toets_eerste_dag
from recurring_orders.services.extra_open_day import (
    EXTRA_OPEN_DAY_MESSAGE,
    extra_open_day_refusal,
)
from recurring_orders.services.template_edit import (
    LocationClosedOnDateError,
    _validate_open_day,
)
from recurring_orders.services.wijzig_formulier import _datums
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

# Open do t/m zo; woensdag 20 mei 2026 is een extra open dag.
WO_13, WO_20, VR_22 = date(2026, 5, 13), date(2026, 5, 20), date(2026, 5, 22)


class _ExtraDagBasis(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        self.location.open_days = [4, 5, 6, 7]
        self.location.extra_open_days = {"2026-05-20": {"from": "08:00", "until": "13:00"}}
        self.location.save(update_fields=["open_days", "extra_open_days"])
        self.bron = self._order(date(2026, 5, 1))  # vrijdag
        self._regel(self.bron, self.brood, 2, Decimal("3.00"))


class ExtraOpenDayRefusalTests(_ExtraDagBasis):
    def test_extra_dag_op_dichte_weekdag_wordt_geweigerd(self) -> None:
        self.assertEqual(extra_open_day_refusal(self.location, WO_20), EXTRA_OPEN_DAY_MESSAGE)

    def test_gewone_open_dag_dichte_dag_en_bezorgen_geven_geen_weigering(self) -> None:
        self.assertIsNone(extra_open_day_refusal(self.location, VR_22))
        self.assertIsNone(extra_open_day_refusal(self.location, WO_13))  # dicht: andere regel
        self.assertIsNone(extra_open_day_refusal(None, WO_20))

    def test_extra_dag_van_ander_afhaalpunt_telt_niet(self) -> None:
        ander = PickupLocation.objects.create(
            tenant=self.tenant, name="Ander punt", open_days=[4, 5, 6, 7]
        )
        self.assertIsNone(extra_open_day_refusal(ander, WO_20))


class VasteBestellingOpExtraDagTests(_ExtraDagBasis):
    def test_starten_op_de_extra_dag_kan_niet(self) -> None:
        self.assertEqual(fout_eerste_dag(self.bron, WO_20, "weekly", []), EXTRA_OPEN_DAY_MESSAGE)
        with self.assertRaises(ScheduleValidationError):
            toets_eerste_dag(self.bron, WO_20, "weekly", [])

    def test_starten_op_een_gewone_dag_kan_nog_steeds(self) -> None:
        self.assertEqual(fout_eerste_dag(self.bron, VR_22, "weekly", []), "")

    def test_gewone_dichte_woensdag_houdt_de_bestaande_melding(self) -> None:
        self.assertIn("dicht", fout_eerste_dag(self.bron, WO_13, "weekly", []))

    def test_volgende_keer_verzetten_naar_de_extra_dag_kan_niet(self) -> None:
        with self.assertRaisesMessage(LocationClosedOnDateError, EXTRA_OPEN_DAY_MESSAGE):
            _validate_open_day(self.location, WO_20)
        _validate_open_day(self.location, VR_22)  # gewone dag: geen fout

    def test_keuzelijst_van_het_wijzigformulier_toont_de_extra_dag_niet(self) -> None:
        datums = _datums(self.schedule, [self.location], bezorging=False)
        isos = [d["iso"] for d in datums[str(self.location.pk)]]
        self.assertIn(VR_22.isoformat(), isos)
        self.assertNotIn(WO_20.isoformat(), isos)
