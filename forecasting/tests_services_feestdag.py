"""Tests voor de feestdag-golf (B4): aanloop/piek/naklap.

De kalender-features (welke dag in welke golf-positie valt) + de empirische
multipliers (aanloop hoog, naklap laag) + de toepassing. Apart bestand
(size-backstop ADR-0007); matcht de `tests_services*`-glob. Puur-functioneel,
geen DB nodig.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.test import SimpleTestCase

from forecasting.services.calendar_features import features_for
from forecasting.services.multipliers import (
    REGIOS,
    MultiplierModel,
    fit_multipliers,
    multiplier_for,
)


def _feat(**overrides: object) -> dict[str, Any]:
    base: dict[str, Any] = {
        "feestdag": False,
        "weekend": False,
        "dag_voor_feestdag": False,
        "aanloop_feestdag": False,
        "na_feestdag": False,
        "vakantie_noord": False,
        "vakantie_midden": False,
        "vakantie_zuid": False,
    }
    base.update(overrides)
    return base


class FeestdagGolfFeatureTests(SimpleTestCase):
    """Koningsdag 2026 = maandag 27 apr, geïsoleerd -> alle golf-posities schoon."""

    def test_dag_ervoor(self) -> None:
        f = features_for(date(2026, 4, 26))  # zondag ervoor
        self.assertTrue(f["dag_voor_feestdag"])
        self.assertFalse(f["aanloop_feestdag"])

    def test_vroege_aanloop(self) -> None:
        f = features_for(date(2026, 4, 24))  # 3 dagen ervoor
        self.assertTrue(f["aanloop_feestdag"])
        self.assertFalse(f["dag_voor_feestdag"])

    def test_naklap(self) -> None:
        f = features_for(date(2026, 4, 28))  # dag erna
        self.assertTrue(f["na_feestdag"])
        self.assertFalse(f["feestdag"])

    def test_gewone_dag_geen_golf(self) -> None:
        f = features_for(date(2026, 3, 10))
        self.assertFalse(f["dag_voor_feestdag"])
        self.assertFalse(f["aanloop_feestdag"])
        self.assertFalse(f["na_feestdag"])


class FeestdagGolfMultiplierTests(SimpleTestCase):
    def _golf_samples(self) -> list[tuple[dict[str, Any], float]]:
        # Normaal 20, aanloop drukker (40, opbouw), naklap doods (10, dal).
        samples = [(_feat(), 20.0) for _ in range(5)]
        samples += [(_feat(aanloop_feestdag=True), 40.0) for _ in range(3)]
        samples += [(_feat(na_feestdag=True), 10.0) for _ in range(3)]
        return samples

    def test_aanloop_boven_1_naklap_onder_1(self) -> None:
        model = fit_multipliers(self._golf_samples())
        self.assertGreater(model.aanloop_feestdag, 1.0)
        self.assertLess(model.na_feestdag, 1.0)

    def test_dunne_historie_neutraal(self) -> None:
        samples = [(_feat(), 20.0) for _ in range(5)]
        samples += [(_feat(aanloop_feestdag=True), 40.0) for _ in range(2)]  # <3 -> neutraal
        model = fit_multipliers(samples)
        self.assertEqual(model.aanloop_feestdag, 1.0)

    def test_multiplier_past_de_golf_toe(self) -> None:
        model = MultiplierModel(
            {r: 1.0 for r in REGIOS}, 1.5, 1.5, 1.2, 1.0, aanloop_feestdag=1.3, na_feestdag=0.7
        )
        self.assertAlmostEqual(multiplier_for(model, _feat(aanloop_feestdag=True)), 1.3)
        self.assertAlmostEqual(multiplier_for(model, _feat(na_feestdag=True)), 0.7)
        # De dag zelf pakt de piek, niet de golf-positie.
        self.assertAlmostEqual(multiplier_for(model, _feat(feestdag=True)), 1.5)

    def test_feestdag_in_weekend_blijft_werken(self) -> None:
        model = MultiplierModel(
            {r: 1.0 for r in REGIOS}, 1.8, 1.4, 1.2, 1.0, aanloop_feestdag=1.3, na_feestdag=0.7
        )
        self.assertAlmostEqual(multiplier_for(model, _feat(feestdag=True, weekend=True)), 1.8)
