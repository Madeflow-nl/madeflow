"""Codebase patronen scanner.

Scant op MadeFlow-specifieke security en kwaliteitspatronen:
- |safe in templates (XSS risico)
- request.POST/GET.get() zonder Form validatie
- mark_safe() aanroepen
- .objects.all() zonder tenant filter
- json.dumps in templates
- redirect() met user input
"""

from __future__ import annotations

import re
from pathlib import Path
from re import Pattern

from .base import Category, CheckMeta, Finding, Severity, resolve_app

meta = CheckMeta(
    id="patterns",
    name="Codebase Patronen",
    version="1.0",
    weight=0.5,
    category=Category.PATTERN,
    description="Scant op security- en kwaliteitspatronen in code en templates",
)

# Directories om te skippen
_SKIP_DIRS = {
    ".venv",
    "venv",
    "node_modules",
    "migrations",
    "__pycache__",
    ".git",
    "audit_results",
    "staticfiles",
    ".claude",
}

_PATTERNS: list[dict[str, str | Pattern[str] | None]] = [
    {
        "id": "safe_filter",
        "label": "|safe in templates",
        "description": "Template output zonder escaping - XSS risico",
        "glob": "**/*.html",
        "regex": re.compile(r"\|\s*safe(?!\s*\w)"),
        "exclude_regex": re.compile(r"json_script|{#.*\|safe"),
        "severity": Severity.MEDIUM,
    },
    {
        "id": "request_post_get",
        "label": "request.POST/GET.get()",
        "description": "Directe input zonder Django Form validatie",
        "glob": "**/*.py",
        "regex": re.compile(r"request\.(POST|GET)\.get\("),
        "exclude_regex": None,
        "severity": Severity.MEDIUM,
    },
    {
        "id": "mark_safe",
        "label": "mark_safe() aanroepen",
        "description": "Handmatig escaping uitschakelen",
        "glob": "**/*.py",
        "regex": re.compile(r"mark_safe\("),
        "exclude_regex": None,
        "severity": Severity.HIGH,
    },
    {
        "id": "objects_all",
        "label": ".objects.all() zonder tenant",
        "description": "QuerySet zonder tenant filter - cross-tenant risico",
        "glob": "**/*.py",
        "regex": re.compile(r"\.objects\.all\(\)"),
        "exclude_regex": re.compile(r"migrations/|management/commands/|admin\.py|test"),
        "severity": Severity.HIGH,
    },
    {
        "id": "json_dumps_template",
        "label": "json.dumps in templates",
        "description": "Script injection risico - gebruik |json_script",
        "glob": "**/*.html",
        "regex": re.compile(r"json\.dumps|json_dumps"),
        "exclude_regex": None,
        "severity": Severity.HIGH,
    },
    {
        "id": "redirect_unchecked",
        "label": "redirect() met user input",
        "description": "Mogelijke open redirect",
        "glob": "**/*.py",
        "regex": re.compile(r"redirect\(.*request\.(POST|GET)\.get"),
        "exclude_regex": None,
        "severity": Severity.CRITICAL,
    },
]


def _should_skip(path: Path) -> bool:
    return any(part in _SKIP_DIRS for part in path.parts)


def run(base_dir: Path, apps: list[str]) -> list[Finding]:
    """Scan codebase op security- en kwaliteitspatronen."""
    findings: list[Finding] = []

    for pat in _PATTERNS:
        glob_pattern = str(pat["glob"])
        regex: Pattern[str] = pat["regex"]  # type: ignore[assignment]
        exclude_regex: Pattern[str] | None = pat["exclude_regex"]  # type: ignore[assignment]
        severity: Severity = pat["severity"]  # type: ignore[assignment]

        for filepath in base_dir.rglob(glob_pattern):
            if _should_skip(filepath):
                continue
            try:
                content = filepath.read_text(errors="ignore")
            except OSError:
                continue

            rel_path = str(filepath.relative_to(base_dir))

            for lineno, line in enumerate(content.splitlines(), 1):
                if regex.search(line):
                    if exclude_regex and exclude_regex.search(str(filepath) + line):
                        continue
                    findings.append(
                        Finding(
                            check_id=f"pattern:{pat['id']}",
                            title=str(pat["label"]),
                            description=str(pat["description"]),
                            severity=severity,
                            category=Category.PATTERN,
                            file=rel_path,
                            line=lineno,
                            app=resolve_app(rel_path, apps),
                            code_sample=line.strip()[:120],
                        )
                    )

    return findings
