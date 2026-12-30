"""Deterministisch contract voor leafselectie en findingconsolidatie."""

from __future__ import annotations

import unittest
from pathlib import Path
from typing import Any

from django.test import SimpleTestCase

from audit_checks.bakteamrood_consolidation import (
    ConsolidationError,
    consolidate_findings,
    select_leaf_questions,
    smoke_contracts,
    validate_delta_baseline,
)

ROOT = Path(__file__).resolve().parents[1]
CONTRACT_FILES_AVAILABLE = all(
    (ROOT / "docs" / "werkwijze" / "bakteamrood" / name).is_file()
    for name in ("CONTRACT.md", "COVERAGE.yml", "FINDING_SCHEMA.md", "TEAM.yml")
)
SKILL_AVAILABLE = (ROOT / ".claude" / "skills" / "bakteamrood" / "SKILL.md").is_file()


def _finding(**changes: Any) -> dict[str, Any]:
    finding = {
        "id": "BTR-2026-0001",
        "title": "Onveilige grens",
        "severity": "medium",
        "confidence": "high",
        "status": "open",
        "environment": "worktree",
        "owner": "application_security",
        "location": "app/example.py:10",
        "cause": "url-zonder-ip-controle",
        "sink": "uitgaande-http-client",
        "evidence": "Private host bereikt in synthetische test",
        "self_rebuttal": "Redirectpad en directe invoer beide gecontroleerd",
        "deduplication_key": "url-zonder-ip-controle::uitgaande-http-client",
        "redaction": "none_required",
    }
    finding.update(changes)
    return finding


class BakteamRoodConsolidationTests(SimpleTestCase):
    @unittest.skipUnless(CONTRACT_FILES_AVAILABLE, "contractdocs ontbreken in runtime-image")
    def test_leafvragen_worden_alleen_voor_gevraagde_lead_geselecteerd(self) -> None:
        selected = select_leaf_questions(ROOT, {"tenant_identity"})

        self.assertEqual(set(selected), {"tenant_identity"})
        self.assertGreaterEqual(len(selected["tenant_identity"]), 2)

    @unittest.skipUnless(CONTRACT_FILES_AVAILABLE, "contractdocs ontbreken in runtime-image")
    def test_onbekende_lead_faalt_in_plaats_van_brede_selectie(self) -> None:
        with self.assertRaises(ConsolidationError):
            select_leaf_questions(ROOT, {"onbekend"})

    def test_dezelfde_oorzaak_en_sink_worden_een_finding(self) -> None:
        duplicate = _finding(
            id="BTR-2026-0002",
            evidence="Dezelfde grens bevestigd door tweede controle",
        )

        consolidated = consolidate_findings([_finding(), duplicate])

        self.assertEqual(len(consolidated), 1)
        self.assertEqual(consolidated[0]["source_ids"], ["BTR-2026-0001", "BTR-2026-0002"])
        self.assertIn("tweede controle", consolidated[0]["evidence"])

    def test_tegenstrijdige_claims_worden_gemarkeerd(self) -> None:
        conflicting = _finding(id="BTR-2026-0002", severity="high", confidence="medium")

        consolidated = consolidate_findings([_finding(), conflicting])

        self.assertTrue(consolidated[0]["conflict"])
        self.assertEqual(consolidated[0]["severity"], "high")
        self.assertEqual(consolidated[0]["conflicting_fields"], ["confidence", "severity"])

    def test_finding_zonder_zelf_weerlegging_faalt(self) -> None:
        with self.assertRaises(ConsolidationError):
            consolidate_findings([_finding(self_rebuttal="")])

    def test_deduplicatiesleutel_moet_oorzaak_plus_sink_zijn(self) -> None:
        with self.assertRaises(ConsolidationError):
            consolidate_findings([_finding(deduplication_key="zelfgekozen")])

    def test_onvergelijkbare_baseline_faalt(self) -> None:
        current = {"repository": "bakery", "comparison_base": "abc", "schema_version": 1}
        baseline = {"repository": "ander", "commit": "abc", "schema_version": 1}

        with self.assertRaises(ConsolidationError):
            validate_delta_baseline(current, baseline)

    def test_vergelijkbare_baseline_wordt_geaccepteerd(self) -> None:
        current = {"repository": "bakery", "comparison_base": "abc", "schema_version": 1}
        baseline = {"repository": "bakery", "commit": "abc", "schema_version": 1}

        validate_delta_baseline(current, baseline)

    def test_gevoelige_evidence_wordt_voor_output_geredigeerd(self) -> None:
        findings = consolidate_findings(
            [_finding(evidence="api_key=synthetic-secret voor iemand@example.invalid")]
        )

        rendered = str(findings)
        self.assertNotIn("synthetic-secret", rendered)
        self.assertNotIn("iemand@example.invalid", rendered)
        self.assertIn("[REDACTED]", rendered)

    @unittest.skipUnless(CONTRACT_FILES_AVAILABLE, "contractdocs ontbreken in runtime-image")
    def test_smoke_valideert_interface_zonder_scan(self) -> None:
        result = smoke_contracts(ROOT)

        self.assertEqual(result["status"], "READY")
        self.assertEqual(result["coordinator"], "bakteamrood")
        self.assertEqual(result["lead_count"], 6)
        self.assertEqual(result["modes"], ["diff", "incident", "pre-release", "repo"])

    @unittest.skipUnless(SKILL_AVAILABLE, "skillbron ontbreekt in runtime-image")
    def test_skill_blijft_dunne_adapter_naar_canonieke_bronnen(self) -> None:
        skill = (ROOT / ".claude" / "skills" / "bakteamrood" / "SKILL.md").read_text()

        self.assertIn("docs/werkwijze/bakteamrood/CONTRACT.md", skill)
        self.assertIn("docs/werkwijze/bakteamrood/TEAM.yml", skill)
        self.assertIn("audit_checks/bakteamrood_runner.py", skill)
        self.assertNotIn("critical:", skill)
        self.assertLess(len(skill.splitlines()), 30)
