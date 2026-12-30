"""Machineleesbare contractchecks voor BakteamROOD."""

from __future__ import annotations

import re
import tomllib
import unittest
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml
from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[1]
CONTRACT_DIR = ROOT / "docs" / "werkwijze" / "bakteamrood"
COVERAGE_PATH = CONTRACT_DIR / "COVERAGE.yml"
CONTRACT_PATH = CONTRACT_DIR / "CONTRACT.md"
SCHEMA_PATH = CONTRACT_DIR / "FINDING_SCHEMA.md"

REQUIRED_ENVIRONMENTS = {"repository", "worktree", "feature_server", "production"}
REQUIRED_FINDING_FIELDS = {
    "id",
    "title",
    "severity",
    "confidence",
    "status",
    "environment",
    "owner",
    "location",
    "cause",
    "sink",
    "evidence",
    "self_rebuttal",
    "deduplication_key",
    "redaction",
}
SECRET_OR_PII = re.compile(
    r"(?i)(?:api[_-]?key|password|authorization)\s*[:=]\s*\S+|"
    r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"
)


def _coverage() -> dict[str, Any]:
    loaded = yaml.safe_load(COVERAGE_PATH.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _coverage_errors(data: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    leads = data.get("leads") or []
    lead_ids = [lead.get("id") for lead in leads if isinstance(lead, dict)]
    if len(leads) != 6 or len(set(lead_ids)) != 6:
        errors.append("coverage vereist precies zes unieke leads")
    if set(data.get("environments") or []) != REQUIRED_ENVIRONMENTS:
        errors.append("alle vaste omgevingslabels zijn verplicht")

    scanners = data.get("scanners") or []
    scanner_ids = [scanner.get("id") for scanner in scanners if isinstance(scanner, dict)]
    if len(scanner_ids) != len(set(scanner_ids)):
        errors.append("scanner-id is dubbel")
    for scanner in scanners:
        errors.extend(_scanner_errors(scanner, lead_ids))

    manual_evidence = data.get("manual_evidence") or []
    manual_ids = [item.get("id") for item in manual_evidence if isinstance(item, dict)]
    if len(manual_ids) != len(set(manual_ids)):
        errors.append("handmatig bewijs-id is dubbel")
    for item in manual_evidence:
        errors.extend(_manual_evidence_errors(item, lead_ids))

    for area in data.get("areas") or []:
        errors.extend(_area_errors(area, lead_ids, scanner_ids, manual_ids))
    return errors


def _scanner_errors(scanner: Any, lead_ids: list[Any]) -> list[str]:
    if not isinstance(scanner, dict):
        return ["scanner is geen mapping"]
    errors: list[str] = []
    missing = {
        "id",
        "owner",
        "command",
        "version_command",
        "output_format",
        "finding_exit_codes",
        "network_required",
        "required",
        "environments",
    } - scanner.keys()
    if missing:
        errors.append(f"scanner mist velden: {sorted(missing)}")
    if scanner.get("owner") not in lead_ids:
        errors.append("scanner zonder geldige eigenaar")
    if not isinstance(scanner.get("command"), list) or not scanner.get("command"):
        errors.append("scanner zonder vaste argv")
    if not isinstance(scanner.get("version_command"), list) or not scanner.get("version_command"):
        errors.append("scanner zonder vast versiecommando")
    return errors


def _manual_evidence_errors(item: Any, lead_ids: list[Any]) -> list[str]:
    if not isinstance(item, dict):
        return ["handmatig bewijs is geen mapping"]
    missing = {"id", "owner", "required", "environments", "procedure"} - item.keys()
    if missing:
        return [f"handmatig bewijs mist velden: {sorted(missing)}"]
    if item.get("owner") not in lead_ids:
        return ["handmatig bewijs zonder geldige eigenaar"]
    return []


def _area_errors(
    area: Any,
    lead_ids: list[Any],
    scanner_ids: list[Any],
    manual_ids: list[Any],
) -> list[str]:
    if not isinstance(area, dict) or area.get("owner") not in lead_ids:
        return ["coveragegebied zonder geldige eigenaar"]
    scanners = area.get("scanners") or []
    manual = area.get("manual_evidence") or []
    if not scanners and not manual:
        return ["coveragegebied zonder bewijs"]
    if not set(scanners).issubset(set(scanner_ids)) or not set(manual).issubset(set(manual_ids)):
        return ["coveragegebied met onbekend bewijs"]
    return []


def _run_status(data: dict[str, Any], available: set[str]) -> str:
    required = {
        scanner["id"] for scanner in data.get("scanners") or [] if scanner.get("required") is True
    }
    return "COMPLETE" if required.issubset(available) else "INCOMPLETE"


def _finding_errors(findings: list[dict[str, Any]], owners: set[str]) -> list[str]:
    errors: list[str] = []
    ids: set[str] = set()
    deduplication_keys: set[str] = set()
    for finding in findings:
        missing = REQUIRED_FINDING_FIELDS - finding.keys()
        if missing:
            errors.append(f"finding mist velden: {sorted(missing)}")
            continue
        if finding["id"] in ids:
            errors.append("finding-id is dubbel")
        ids.add(finding["id"])
        if finding["deduplication_key"] in deduplication_keys:
            errors.append("deduplicatiesleutel is dubbel")
        deduplication_keys.add(finding["deduplication_key"])
        if finding["environment"] not in REQUIRED_ENVIRONMENTS:
            errors.append("finding heeft geen geldige omgeving")
        if finding["owner"] not in owners:
            errors.append("finding heeft geen geldige eigenaar")
        if finding["deduplication_key"] != f"{finding['cause']}::{finding['sink']}":
            errors.append("finding heeft geen oorzaak-plus-sink-sleutel")
        quoted = f"{finding['evidence']} {finding['self_rebuttal']}"
        if SECRET_OR_PII.search(quoted):
            errors.append("finding bevat secret of PII")
    return errors


@unittest.skipUnless(CONTRACT_DIR.is_dir(), "contractdocs ontbreken in runtime-image")
class BakteamRoodCoverageContractTests(SimpleTestCase):
    def test_canonieke_bestanden_bestaan_en_verwijzen_naar_elkaar(self) -> None:
        for path in (CONTRACT_PATH, SCHEMA_PATH, COVERAGE_PATH):
            self.assertTrue(path.is_file(), path)
        contract = CONTRACT_PATH.read_text(encoding="utf-8")
        self.assertIn("FINDING_SCHEMA.md", contract)
        self.assertIn("COVERAGE.yml", contract)
        self.assertIn("INCOMPLETE", contract)

    def test_coverage_is_compleet_en_heeft_zes_eigenaren(self) -> None:
        self.assertEqual(_coverage_errors(_coverage()), [])

    def test_ontbrekende_verplichte_scanner_is_nooit_groen(self) -> None:
        coverage = _coverage()
        required = {scanner["id"] for scanner in coverage["scanners"] if scanner["required"]}
        self.assertEqual(_run_status(coverage, required), "COMPLETE")
        self.assertEqual(_run_status(coverage, required - {next(iter(required))}), "INCOMPLETE")

    def test_coveragegebied_zonder_eigenaar_faalt(self) -> None:
        broken = deepcopy(_coverage())
        broken["areas"][0]["owner"] = "niemand"
        self.assertIn("coveragegebied zonder geldige eigenaar", _coverage_errors(broken))

    def test_coveragegebied_zonder_scanner_of_handmatig_bewijs_faalt(self) -> None:
        broken = deepcopy(_coverage())
        broken["areas"][0].pop("scanners")
        self.assertIn("coveragegebied zonder bewijs", _coverage_errors(broken))

    def test_static_security_adapter_volgt_projectbrede_s_ignores(self) -> None:
        static = next(
            scanner
            for scanner in _coverage()["scanners"]
            if scanner["id"] == "static_security_rules"
        )
        command = static["command"]
        configured = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        ignored = configured["tool"]["ruff"]["lint"]["ignore"]
        expected = sorted(code for code in ignored if code.startswith("S"))
        actual = sorted(command[command.index("--ignore") + 1].split(","))

        self.assertEqual(actual, expected)

    def test_trivy_rapporteert_bevindingen_met_exitcode_een(self) -> None:
        scanner = next(
            scanner
            for scanner in _coverage()["scanners"]
            if scanner["id"] == "container_filesystem_audit"
        )
        command = scanner["command"]

        self.assertEqual(command[command.index("--exit-code") + 1], "1")
        self.assertIn(1, scanner["finding_exit_codes"])

    def test_verplichte_runtime_probe_is_uitvoerbaar(self) -> None:
        scanner = next(
            scanner
            for scanner in _coverage()["scanners"]
            if scanner["id"] == "runtime_configuration_probe"
        )
        probe = ROOT / scanner["command"][0]

        self.assertTrue(probe.is_file())
        self.assertTrue(probe.stat().st_mode & 0o111)


@unittest.skipUnless(CONTRACT_DIR.is_dir(), "contractdocs ontbreken in runtime-image")
class BakteamRoodFindingContractTests(SimpleTestCase):
    def _valid(self) -> dict[str, Any]:
        owner = _coverage()["leads"][0]["id"]
        return {
            "id": "BTR-2026-0001",
            "title": "Voorbeeld zonder gevoelige data",
            "severity": "high",
            "confidence": "confirmed",
            "status": "open",
            "environment": "worktree",
            "owner": owner,
            "location": "payments/example.py:10",
            "cause": "payment-race",
            "sink": "provider-create",
            "evidence": "Gericht testbewijs zonder waarden",
            "self_rebuttal": "Controle herhaald langs het tweede pad",
            "deduplication_key": "payment-race::provider-create",
            "redaction": "none_required",
        }

    def _errors(self, findings: list[dict[str, Any]]) -> list[str]:
        owners = {lead["id"] for lead in _coverage()["leads"]}
        return _finding_errors(findings, owners)

    def test_geldig_finding_contract(self) -> None:
        self.assertEqual(self._errors([self._valid()]), [])

    def test_finding_zonder_omgeving_faalt(self) -> None:
        finding = self._valid()
        finding.pop("environment")
        self.assertTrue(self._errors([finding]))

    def test_dubbele_finding_id_faalt(self) -> None:
        finding = self._valid()
        duplicate = {**finding, "deduplication_key": "andere-sleutel"}
        self.assertIn("finding-id is dubbel", self._errors([finding, duplicate]))

    def test_citaat_met_secret_of_pii_faalt(self) -> None:
        for unsafe in ("api_key=live_example", "klant@example.com"):
            finding = self._valid()
            finding["evidence"] = unsafe
            self.assertIn("finding bevat secret of PII", self._errors([finding]))
