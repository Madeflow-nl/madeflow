"""Service-tests: `wijzig_formulier`, de data achter de wijzig-modal (COMMIT_07).

FIXED_NOW woensdag 6 mei 2026 12:00, cutoff 18:00 + 2 dagen: een bestelling voor
donderdag 7 mei ligt vast, die voor vrijdag 8 mei is nog te wijzigen.
"""

from __future__ import annotations

from datetime import date

from recurring_orders.services.wijzig_formulier import wijzig_formulier
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase


class WijzigFormulierTests(_ExtraInOrderBase):
    def test_klaarstaande_gaat_mee(self) -> None:
        data = wijzig_formulier(self.schedule)

        self.assertEqual(data["melding"]["soort"], "mee")
        self.assertEqual(data["klaarstaande_order"], self.klaar.order_number)
        self.assertEqual(data["ritme"]["frequency"], "weekly")
        self.assertEqual(data["periode_label"], "Per week")
        template = self.schedule.template
        assert template is not None
        self.assertEqual(data["regels"][0]["line_id"], template.lines.get().pk)

    def test_vastliggende_bestelling_geldt_vanaf_de_keer_erna(self) -> None:
        self.klaar.delete()
        vast = self._klaarstaand(date(2026, 5, 7))

        data = wijzig_formulier(self.schedule)

        self.assertEqual(data["melding"]["soort"], "vast")
        self.assertIn(vast.order_number or "", data["melding"]["tekst"])
        self.assertIn("ligt al vast", data["melding"]["tekst"])
        self.assertEqual(data["klaarstaande_order"], "")

    def test_niets_klaar_geen_melding(self) -> None:
        self.klaar.delete()

        data = wijzig_formulier(self.schedule)

        self.assertEqual(data["melding"]["soort"], "")
        self.assertEqual(data["klaarstaande_order"], "")
