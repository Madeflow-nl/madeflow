"""Ruff security rules check.

Draait Ruff met alleen S (bandit/security) rules en filtert bewust
genegeerde regels (S101 assert, S105/S106 hardcoded passwords in tests,
S110 try-except-pass, S311 pseudo-random).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from .base import Category, CheckMeta, Finding, Severity, resolve_app

meta = CheckMeta(
    id="ruff_security",
    name="Ruff Security Rules",
    version="1.0",
    weight=0.5,
    category=Category.SECURITY,
    description="Bandit-style security checks via Ruff S-rules",
)

# Rules die we bewust negeren
_IGNORED_RULES = {"S101", "S105", "S106", "S110", "S311"}

# Severity mapping per rule prefix
_RULE_SEVERITY: dict[str, Severity] = {
    "S602": Severity.CRITICAL,  # subprocess with shell=True
    "S603": Severity.HIGH,  # subprocess untrusted input
    "S607": Severity.MEDIUM,  # partial executable path
    "S608": Severity.HIGH,  # SQL injection
    "S108": Severity.LOW,  # insecure /tmp usage
    "S112": Severity.LOW,  # try-except-continue
}


def run(base_dir: Path, apps: list[str]) -> list[Finding]:
    """Draai Ruff met alleen S (security) rules."""
    try:
        result = subprocess.run(  # noqa: S603
            [  # noqa: S607
                "ruff",
                "check",
                str(base_dir),
                "--select",
                "S",
                "--output-format",
                "json",
                "--quiet",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except FileNotFoundError:
        return [
            Finding(
                check_id="ruff_security",
                title="Ruff niet geinstalleerd",
                description="ruff binary niet gevonden - installeer via pip",
                severity=Severity.INFO,
                category=Category.SECURITY,
            )
        ]

    findings_raw = json.loads(result.stdout) if result.stdout else []
    findings: list[Finding] = []

    for f in findings_raw:
        code = f.get("code", "")
        if code in _IGNORED_RULES:
            continue

        rel_path = f.get("filename", "")
        try:
            rel_path = str(Path(rel_path).relative_to(base_dir))
        except ValueError:
            pass

        findings.append(
            Finding(
                check_id=f"ruff_security:{code}",
                title=f"{code}: {f.get('message', '')}",
                description=f.get("message", ""),
                severity=_RULE_SEVERITY.get(code, Severity.MEDIUM),
                category=Category.SECURITY,
                file=rel_path,
                line=f.get("location", {}).get("row", 0),
                app=resolve_app(rel_path, apps),
                metadata={"rule": code},
            )
        )

    return findings
