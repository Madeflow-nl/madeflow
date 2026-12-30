"""Keuzes op de pakbon met aantal (PLAN_KEUZELIJSTEN COMMIT_14, ADR-0025)."""

from __future__ import annotations

from django.test import SimpleTestCase

from orders.utils import keuze_tekst


class KeuzeTekstTests(SimpleTestCase):
    def test_een_keer_alleen_de_naam(self) -> None:
        self.assertEqual(keuze_tekst({"name": "Gesneden"}), "Gesneden")
        self.assertEqual(keuze_tekst({"name": "Gesneden", "aantal": 1}), "Gesneden")

    def test_vaker_met_aantal(self) -> None:
        self.assertEqual(keuze_tekst({"name": "Pistache", "aantal": 2}), "Pistache 2x")
