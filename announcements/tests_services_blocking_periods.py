"""blocking_periods_for en einde_dicht: sluitingen als perioden (PLAN_LEVERING_ANDERE_DAG COMMIT_1).

Gebruikt door de klantagenda (`shop.services.agenda`) om gesloten ritmedagen te herkennen zonder
query per datum. Zelfde locatieregel als `blocked_dates_for`.
"""

from __future__ import annotations

from datetime import date

from announcements.services import blocking_periods_for, einde_dicht
from shop.tests_services_agenda import VR_15, VR_22
from shop.tests_services_agenda_gesloten import ZA_30_MEI, _GeslotenBase


class EindeDichtTests(_GeslotenBase):
    def test_aansluitende_sluitingen_tellen_als_een(self) -> None:
        self._sluiting(date(2026, 5, 20), date(2026, 5, 25))
        self._sluiting(date(2026, 5, 26), ZA_30_MEI)
        periodes = blocking_periods_for(self.tenant, vanaf=date(2026, 5, 6))
        self.assertEqual(einde_dicht(periodes, self.location.pk, VR_22), ZA_30_MEI)

    def test_open_dag_geeft_none(self) -> None:
        self._sluiting(date(2026, 5, 20), ZA_30_MEI)
        periodes = blocking_periods_for(self.tenant, vanaf=date(2026, 5, 6))
        self.assertIsNone(einde_dicht(periodes, self.location.pk, VR_15))

    def test_bezorgen_ziet_alleen_tenantbrede_sluitingen(self) -> None:
        self._sluiting(VR_22, VR_22, locaties=[self.location])
        periodes = blocking_periods_for(self.tenant, vanaf=date(2026, 5, 6))
        self.assertIsNone(einde_dicht(periodes, None, VR_22))
        self.assertEqual(einde_dicht(periodes, self.location.pk, VR_22), VR_22)

    def test_afgelopen_sluiting_wordt_niet_opgehaald(self) -> None:
        self._sluiting(date(2026, 4, 1), date(2026, 4, 30))
        self.assertEqual(blocking_periods_for(self.tenant, vanaf=date(2026, 5, 6)), [])
