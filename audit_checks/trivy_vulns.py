"""Trivy vulnerability en misconfiguration scanner.

Scant de codebase op bekende CVE's in dependencies
en misconfiguraties in Dockerfiles en configuratie.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from .base import Category, CheckMeta, Finding, Severity, resolve_app

meta = CheckMeta(
    id="trivy_vulns",
    name="Trivy Vulnerability Scan",
    version="1.0",
    weight=2.0,
    category=Category.VULNERABILITY,
    description="Scant op CVE's in dependencies en misconfiguraties",
)

_TRIVY_SEVERITY: dict[str, Severity] = {
    "CRITICAL": Severity.CRITICAL,
    "HIGH": Severity.HIGH,
    "MEDIUM": Severity.MEDIUM,
    "LOW": Severity.LOW,
    "UNKNOWN": Severity.INFO,
}


def run(base_dir: Path, apps: list[str]) -> list[Finding]:
    """Draai Trivy vulnerability + misconfig scan."""
    try:
        result = subprocess.run(  # noqa: S603
            [  # noqa: S607
                "trivy",
                "fs",
                "--scanners",
                "vuln,misconfig",
                "--format",
                "json",
                "--quiet",
                str(base_dir),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except FileNotFoundError:
        return [
            Finding(
                check_id="trivy_vulns",
                title="Trivy niet geinstalleerd",
                description="trivy binary niet gevonden",
                severity=Severity.INFO,
                category=Category.VULNERABILITY,
            )
        ]

    if result.returncode != 0 and not result.stdout:
        return [
            Finding(
                check_id="trivy_vulns",
                title="Trivy scan mislukt",
                description=result.stderr[:500] if result.stderr else "Onbekende fout",
                severity=Severity.INFO,
                category=Category.VULNERABILITY,
            )
        ]

    data = json.loads(result.stdout) if result.stdout else {}
    results_list = data.get("Results", [])
    findings: list[Finding] = []

    for target in results_list:
        for v in target.get("Vulnerabilities") or []:
            sev_str = v.get("Severity", "UNKNOWN").upper()
            pkg = v.get("PkgName", "")
            vuln_id = v.get("VulnerabilityID", "")

            findings.append(
                Finding(
                    check_id=f"trivy_vulns:vuln:{vuln_id}",
                    title=f"{vuln_id}: {pkg}",
                    description=v.get("Title", ""),
                    severity=_TRIVY_SEVERITY.get(sev_str, Severity.INFO),
                    category=Category.VULNERABILITY,
                    metadata={
                        "package": pkg,
                        "installed": v.get("InstalledVersion", ""),
                        "fixed": v.get("FixedVersion", ""),
                        "vuln_id": vuln_id,
                    },
                )
            )

        for m in target.get("Misconfigurations") or []:
            sev_str = m.get("Severity", "UNKNOWN").upper()
            rel_path = target.get("Target", "")
            try:
                rel_path = str(Path(rel_path).relative_to(base_dir))
            except (ValueError, TypeError):
                pass

            findings.append(
                Finding(
                    check_id=f"trivy_vulns:misconfig:{m.get('ID', '')}",
                    title=m.get("Title", ""),
                    description=m.get("Message", ""),
                    severity=_TRIVY_SEVERITY.get(sev_str, Severity.INFO),
                    category=Category.VULNERABILITY,
                    file=rel_path,
                    app=resolve_app(rel_path, apps),
                    metadata={"misconfig_id": m.get("ID", "")},
                )
            )

    return findings
