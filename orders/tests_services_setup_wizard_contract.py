"""Stappencontract en inrichtingsregister van de boekhoudwizard (PLAN_BOEKHOUDWIZARD, W1)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from unittest import mock

from django.test import SimpleTestCase

from orders.services.setup_wizard import registry
from orders.services.setup_wizard.contract import (
    ALL_STEP_KINDS,
    REQUIRED_PLUG_STEPS,
    STEP_CONNECT,
    STEP_JOURNALS,
    STEP_MONEY,
    STEP_PACKAGE,
    STEP_REVIEW,
    Field,
    Option,
    PlugFacts,
    SetupPlug,
    SetupPlugError,
    Step,
    Suggestion,
    wizard_steps,
)
from orders.services.setup_wizard.registry import UnknownSetupPackage, plug_for

_WIZARD_DIR = Path(__file__).resolve().parent / "services" / "setup_wizard"
# De namen die alleen het register en de stekkers mogen noemen (PROVIDER_CHOICES in AccountingConfig).
_PACKAGE_NAMES = re.compile(r"\b(exact|snelstart|moneybird)\b", re.IGNORECASE)
_BRANCH = re.compile(r"""provider\s*(==|!=|in\s*\()""")


class FakePlug:
    """Een verzonnen pakket dat elke stap behalve de wizard-eigen stappen kent."""

    def __init__(self, kinds: tuple[str, ...]) -> None:
        self.kinds = kinds
        self.saved: dict[str, Any] | None = None

    def steps(self, config: Any, facts: PlugFacts) -> list[Step]:
        field = Field(
            key="revenue_9", label="Omzet 9%", help="Waar de omzet heen gaat", kind="revenue"
        )
        return [Step(kind=k, fields=(field,) if k != STEP_CONNECT else ()) for k in self.kinds]

    def options(self, config: Any, field: Field) -> list[Option]:
        return [Option(id="a1", code="8010", name="Omzet laag", kind="revenue")]

    def suggest(self, config: Any, field: Field) -> Suggestion | None:
        return Suggestion(option_id="a1", reason="Standaard omzetrekening laag tarief")

    def fits(self, config: Any, field: Field, option: Option) -> bool:
        return option.kind == field.kind

    def current(self, config: Any) -> dict[str, Any]:
        return {}

    def validate(self, config: Any, answers: dict[str, Any], facts: PlugFacts) -> list[str]:
        return [] if answers.get("revenue_9") == "a1" else ["Kies een omzetrekening voor 9%"]

    def save(self, config: Any, answers: dict[str, Any], facts: PlugFacts) -> None:
        self.saved = dict(answers)


_PLUG_KINDS = tuple(k for k in ALL_STEP_KINDS if k not in (STEP_PACKAGE, STEP_REVIEW))


class WizardStepsTests(SimpleTestCase):
    def test_nep_stekker_doorloopt_alle_stapsoorten(self) -> None:
        plug = FakePlug(_PLUG_KINDS)
        self.assertIsInstance(plug, SetupPlug)
        kinds = [s.kind for s in wizard_steps(plug, config=None, facts=PlugFacts())]
        self.assertEqual(kinds, list(ALL_STEP_KINDS))
        self.assertEqual(kinds[0], STEP_PACKAGE)
        self.assertEqual(kinds[-1], STEP_REVIEW)

    def test_stap_die_de_stekker_weglaat_verschijnt_niet(self) -> None:
        plug = FakePlug(tuple(k for k in _PLUG_KINDS if k != STEP_JOURNALS))
        kinds = [s.kind for s in wizard_steps(plug, config=None, facts=PlugFacts())]
        self.assertNotIn(STEP_JOURNALS, kinds)
        self.assertEqual(len(kinds), len(ALL_STEP_KINDS) - 1)

    def test_volgorde_komt_van_het_contract_niet_van_de_stekker(self) -> None:
        plug = FakePlug(tuple(reversed(_PLUG_KINDS)))
        kinds = [s.kind for s in wizard_steps(plug, config=None, facts=PlugFacts())]
        self.assertEqual(kinds, list(ALL_STEP_KINDS))

    def test_verplichte_stap_weglaten_faalt(self) -> None:
        for missing in REQUIRED_PLUG_STEPS:
            plug = FakePlug(tuple(k for k in _PLUG_KINDS if k != missing))
            with self.subTest(missing=missing), self.assertRaises(SetupPlugError):
                wizard_steps(plug, config=None, facts=PlugFacts())

    def test_onbekende_stapsoort_faalt(self) -> None:
        with self.assertRaises(SetupPlugError):
            wizard_steps(FakePlug((*_PLUG_KINDS, "onbekend")), config=None, facts=PlugFacts())

    def test_dubbele_stap_faalt(self) -> None:
        with self.assertRaises(SetupPlugError):
            wizard_steps(FakePlug((*_PLUG_KINDS, STEP_MONEY)), config=None, facts=PlugFacts())

    def test_stekker_mag_wizard_stappen_niet_zelf_leveren(self) -> None:
        for own in (STEP_PACKAGE, STEP_REVIEW):
            with self.subTest(own=own), self.assertRaises(SetupPlugError):
                wizard_steps(FakePlug((own, *_PLUG_KINDS)), config=None, facts=PlugFacts())


class RegistryTests(SimpleTestCase):
    def test_bekende_naam_geeft_de_stekker(self) -> None:
        plug = FakePlug(_PLUG_KINDS)
        with mock.patch.dict(registry._PLUGS, {"proefpakket": plug}):
            self.assertIs(plug_for("proefpakket"), plug)
            self.assertIn("proefpakket", registry.packages())

    def test_onbekende_naam_faalt_in_plaats_van_lege_wizard(self) -> None:
        for name in ("bestaatniet", "", None):
            with self.subTest(name=name), self.assertRaises(UnknownSetupPackage):
                plug_for(name)

    def test_register_staat_los_van_de_boekafspraak(self) -> None:
        source = (_WIZARD_DIR / "registry.py").read_text(encoding="utf-8")
        self.assertNotIn("providers.registry", source)


class ArchitectureTests(SimpleTestCase):
    def _sources(self) -> dict[str, str]:
        return {p.name: p.read_text(encoding="utf-8") for p in _WIZARD_DIR.glob("*.py")}

    def test_geen_pakketnaam_in_de_wizard(self) -> None:
        for name, source in self._sources().items():
            if name == "registry.py" or name.endswith("_plug.py"):
                continue  # register en stekkers zijn per pakket; de rest van de wizard niet
            with self.subTest(module=name):
                self.assertIsNone(_PACKAGE_NAMES.search(source))

    def test_geen_provider_tak_in_de_wizard(self) -> None:
        for name, source in self._sources().items():
            with self.subTest(module=name):
                self.assertIsNone(_BRANCH.search(source))

    def test_architectuurtest_herkent_een_overtreding(self) -> None:
        self.assertIsNotNone(_PACKAGE_NAMES.search('if name == "Exact":'))
        self.assertIsNotNone(_BRANCH.search('if config.provider == "x":'))
