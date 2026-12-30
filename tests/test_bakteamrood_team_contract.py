"""Contractchecks voor de BakteamROOD-coordinator en zijn zes leads."""

from __future__ import annotations

import unittest
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml
from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[1]
TEAM_PATH = ROOT / "docs" / "werkwijze" / "bakteamrood" / "TEAM.yml"
COVERAGE_PATH = ROOT / "docs" / "werkwijze" / "bakteamrood" / "COVERAGE.yml"

EXPECTED_SEVERITY = {
    "critical": "Directe brede compromittering, tenantoverschrijding of onbegrensd financieel verlies",
    "high": "Praktisch misbruikbare fout met materiele vertrouwelijkheids-, integriteits- of geldimpact",
    "medium": "Begrensde beveiligingsfout die aanvullende voorwaarden of toegang vereist",
    "low": "Beperkte blootstelling of ontbrekende hardening zonder direct misbruikpad",
    "info": "Controlebewijs of observatie zonder aangetoonde kwetsbaarheid",
}
READ_ONLY_TOOLS = {"read_file", "search_files", "read_only_git"}
FORBIDDEN_TOOLS = {
    "write_file",
    "edit_file",
    "database_write",
    "network",
    "external_side_effect",
    "agent_spawn",
}


def _yaml(path: Path) -> dict[str, Any]:
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _errors(team: dict[str, Any], coverage: dict[str, Any]) -> list[str]:
    return [
        *_coordinator_errors(team, coverage),
        *_hierarchy_errors(team),
        *_helper_errors(team),
        *_policy_errors(team),
        *_lead_errors(team, coverage),
    ]


def _coordinator_errors(team: dict[str, Any], coverage: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    coordinator = team.get("coordinator") or {}
    if coordinator.get("id") != coverage.get("coordinator"):
        errors.append("coordinator wijkt af van coverage")
    required_ownership = {"scope", "coverage", "leaf_selection", "consolidation", "final_report"}
    if set(coordinator.get("owns") or []) != required_ownership:
        errors.append("coordinator mist exclusief eigenaarschap")
    return errors


def _hierarchy_errors(team: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    hierarchy = team.get("hierarchy") or {}
    if hierarchy.get("max_depth") != 3:
        errors.append("hierarchie is niet exact drie lagen")
    if hierarchy.get("spawn_owner") != "coordinator":
        errors.append("agentstart is niet van coordinator")
    if hierarchy.get("lead_may_spawn") is not False or hierarchy.get("leaf_may_spawn") is not False:
        errors.append("recursieve agentstart is toegestaan")
    return errors


def _helper_errors(team: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    helper_policy = team.get("helper_policy") or {}
    if helper_policy.get("mode") != "read_only":
        errors.append("helpers zijn niet read-only")
    if set(helper_policy.get("allowed_tools") or []) != READ_ONLY_TOOLS:
        errors.append("helper krijgt onbekende of schrijvende tool")
    if not FORBIDDEN_TOOLS.issubset(set(helper_policy.get("forbidden_tools") or [])):
        errors.append("verboden side-effects zijn niet volledig")
    return errors


def _policy_errors(team: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    evidence = team.get("evidence_policy") or {}
    if evidence.get("source") != "shared" or evidence.get("self_rebuttal_required") is not True:
        errors.append("gedeeld bewijs of zelf-weerlegging ontbreekt")
    if team.get("severity_definitions") != EXPECTED_SEVERITY:
        errors.append("severitydefinities zijn gewijzigd")
    return errors


def _lead_errors(team: dict[str, Any], coverage: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    leads = team.get("leads") or []
    lead_ids = [lead.get("id") for lead in leads if isinstance(lead, dict)]
    coverage_ids = [lead.get("id") for lead in coverage.get("leads") or []]
    if len(leads) != 6 or lead_ids != coverage_ids or len(set(lead_ids)) != 6:
        errors.append("team heeft niet exact de zes coverageleads")
    for lead in leads:
        if not isinstance(lead, dict):
            errors.append("lead is geen mapping")
            continue
        if lead.get("uses_shared_evidence") is not True:
            errors.append("lead gebruikt niet het gedeelde bewijs")
        questions = lead.get("leaf_questions") or []
        if len(questions) < 2 or any(
            not isinstance(question, str) or not question.endswith("?") for question in questions
        ):
            errors.append("lead mist concrete leafvragen")
        if "severity_definitions" in lead or "severity_overrides" in lead:
            errors.append("lead verandert severity")
    return errors


@unittest.skipUnless(
    TEAM_PATH.is_file() and COVERAGE_PATH.is_file(),
    "contractdocs ontbreken in runtime-image",
)
class BakteamRoodTeamContractTests(SimpleTestCase):
    def setUp(self) -> None:
        self.team = _yaml(TEAM_PATH)
        self.coverage = _yaml(COVERAGE_PATH)

    def test_canoniek_teamcontract_is_geldig(self) -> None:
        self.assertEqual(_errors(self.team, self.coverage), [])

    def test_zevende_lead_faalt(self) -> None:
        broken = deepcopy(self.team)
        broken["leads"].append(deepcopy(broken["leads"][0]))
        broken["leads"][-1]["id"] = "extra_lead"
        self.assertIn("team heeft niet exact de zes coverageleads", _errors(broken, self.coverage))

    def test_lead_mag_severity_niet_overschrijven(self) -> None:
        broken = deepcopy(self.team)
        broken["leads"][0]["severity_overrides"] = {"high": "laag"}
        self.assertIn("lead verandert severity", _errors(broken, self.coverage))

    def test_schrijftool_voor_helper_faalt(self) -> None:
        broken = deepcopy(self.team)
        broken["helper_policy"]["allowed_tools"].append("write_file")
        self.assertIn("helper krijgt onbekende of schrijvende tool", _errors(broken, self.coverage))

    def test_recursieve_agentstart_faalt(self) -> None:
        broken = deepcopy(self.team)
        broken["hierarchy"]["lead_may_spawn"] = True
        self.assertIn("recursieve agentstart is toegestaan", _errors(broken, self.coverage))

    def test_leafvraag_moet_concreet_zijn(self) -> None:
        broken = deepcopy(self.team)
        broken["leads"][0]["leaf_questions"] = ["onderzoek dit"]
        self.assertIn("lead mist concrete leafvragen", _errors(broken, self.coverage))
