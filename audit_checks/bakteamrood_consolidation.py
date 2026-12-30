"""Deterministische consolidatie en contractsmoke voor BakteamROOD."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import yaml

from audit_checks.bakteamrood_runner import BAKTEAMROOD_MODES, redact_output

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
SEVERITY_RANK = {"critical": 5, "high": 4, "medium": 3, "low": 2, "info": 1}
CONFLICT_FIELDS = (
    "title",
    "severity",
    "confidence",
    "status",
    "environment",
    "owner",
    "location",
    "cause",
    "sink",
)


class ConsolidationError(ValueError):
    """Ongeldige of onvergelijkbare BakteamROOD-input."""


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConsolidationError(f"Contract is onleesbaar: {path.name}") from exc
    if not isinstance(loaded, dict):
        raise ConsolidationError(f"Contract is geen mapping: {path.name}")
    return loaded


def select_leaf_questions(workspace: Path, lead_ids: set[str]) -> dict[str, list[str]]:
    """Selecteer alleen expliciet gevraagde leads; nooit automatisch alle vragen."""
    team = _load_yaml(workspace / "docs" / "werkwijze" / "bakteamrood" / "TEAM.yml")
    leads = {
        str(lead.get("id")): lead for lead in team.get("leads") or [] if isinstance(lead, dict)
    }
    if not lead_ids or not lead_ids.issubset(leads):
        raise ConsolidationError("Leafselectie vereist bekende, expliciete lead-id's.")
    return {
        lead_id: list(leads[lead_id].get("leaf_questions") or []) for lead_id in sorted(lead_ids)
    }


def consolidate_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Valideer, redigeer en dedupliceer op oorzaak plus sink."""
    validated = [_validated_finding(finding) for finding in findings]
    ids = [finding["id"] for finding in validated]
    if len(ids) != len(set(ids)):
        raise ConsolidationError("Finding-id is niet uniek.")
    groups: dict[str, list[dict[str, str]]] = defaultdict(list)
    for finding in validated:
        groups[finding["deduplication_key"]].append(finding)
    return [_merge_group(groups[key]) for key in sorted(groups)]


def _validated_finding(finding: dict[str, Any]) -> dict[str, str]:
    missing = REQUIRED_FINDING_FIELDS - finding.keys()
    if missing:
        raise ConsolidationError(f"Finding mist velden: {sorted(missing)}")
    normalized: dict[str, str] = {}
    for field in REQUIRED_FINDING_FIELDS:
        value = finding[field]
        if not isinstance(value, str) or not value.strip():
            raise ConsolidationError(f"Findingveld is leeg of ongeldig: {field}")
        normalized[field] = value.strip()
    if normalized["severity"] not in SEVERITY_RANK:
        raise ConsolidationError("Finding heeft ongeldige severity.")
    expected_key = f"{normalized['cause']}::{normalized['sink']}"
    if normalized["deduplication_key"] != expected_key:
        raise ConsolidationError("Deduplicatiesleutel is niet oorzaak plus sink.")
    return {key: redact_output(value) for key, value in normalized.items()}


def _merge_group(group: list[dict[str, str]]) -> dict[str, Any]:
    ordered = sorted(group, key=lambda item: (-SEVERITY_RANK[item["severity"]], item["id"]))
    merged: dict[str, Any] = dict(ordered[0])
    merged["source_ids"] = sorted(item["id"] for item in group)
    merged["evidence"] = " | ".join(sorted({item["evidence"] for item in group}))
    merged["self_rebuttal"] = " | ".join(sorted({item["self_rebuttal"] for item in group}))
    conflicts = sorted(
        field for field in CONFLICT_FIELDS if len({item[field] for item in group}) > 1
    )
    merged["conflict"] = bool(conflicts)
    merged["conflicting_fields"] = conflicts
    return merged


def validate_delta_baseline(current: dict[str, Any], baseline: dict[str, Any]) -> None:
    """Weiger een delta als repository, schema of vergelijkingscommit niet overeenkomt."""
    comparable = (
        current.get("repository") == baseline.get("repository")
        and current.get("schema_version") == baseline.get("schema_version")
        and current.get("comparison_base") == baseline.get("commit")
        and all(
            isinstance(value, str) and value
            for value in (
                current.get("repository"),
                current.get("comparison_base"),
                baseline.get("commit"),
            )
        )
    )
    if not comparable:
        raise ConsolidationError("Baseline is niet vergelijkbaar met de huidige run.")


def smoke_contracts(workspace: Path) -> dict[str, Any]:
    """Valideer de statische interface zonder scanners, agents of netwerk."""
    contract_dir = workspace / "docs" / "werkwijze" / "bakteamrood"
    coverage = _load_yaml(contract_dir / "COVERAGE.yml")
    team = _load_yaml(contract_dir / "TEAM.yml")
    leads = team.get("leads") or []
    coverage_leads = coverage.get("leads") or []
    team_ids = [lead.get("id") for lead in leads if isinstance(lead, dict)]
    coverage_ids = [lead.get("id") for lead in coverage_leads if isinstance(lead, dict)]
    if team.get("coordinator", {}).get("id") != coverage.get("coordinator"):
        raise ConsolidationError("Coordinatorcontracten spreken elkaar tegen.")
    if len(team_ids) != 6 or team_ids != coverage_ids:
        raise ConsolidationError("Leadcontracten spreken elkaar tegen.")
    return {
        "status": "READY",
        "coordinator": coverage["coordinator"],
        "lead_count": len(team_ids),
        "modes": list(BAKTEAMROOD_MODES),
        "environments": list(coverage.get("environments") or []),
        "scanner_count": len(coverage.get("scanners") or []),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Valideer de BakteamROOD-interface zonder LLM.")
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--smoke", action="store_true", required=True)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(smoke_contracts(args.workspace.resolve()), sort_keys=True))
    except ConsolidationError as exc:
        print(json.dumps({"status": "INCOMPLETE", "error": str(exc)}, sort_keys=True))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
