"""MisluktePogingenFilterForm: whitelist op periode, standaard deze week."""

from __future__ import annotations

from django.test import SimpleTestCase

from orders.forms_mislukte_pogingen import MisluktePogingenFilterForm


class MisluktePogingenFilterFormTests(SimpleTestCase):
    def _periode(self, data: dict[str, str]) -> str:
        return MisluktePogingenFilterForm(data).gekozen_periode()

    def test_geldige_periodes(self) -> None:
        for periode in ("vandaag", "week", "alles"):
            with self.subTest(periode=periode):
                self.assertEqual(self._periode({"periode": periode}), periode)

    def test_leeg_of_onbekend_is_week(self) -> None:
        self.assertEqual(self._periode({}), "week")
        self.assertEqual(self._periode({"periode": "<b>"}), "week")
        self.assertEqual(self._periode({"periode": "x" * 50}), "week")
