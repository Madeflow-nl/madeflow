"""Base types voor het SuperAudit check systeem.

Elke check module in audit_checks/ implementeert de CheckInterface.
Findings worden genormaliseerd naar de Finding dataclass.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Protocol


class Severity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


class Category(str, Enum):
    SECURITY = "security"
    COMPLEXITY = "complexity"
    VULNERABILITY = "vulnerability"
    PATTERN = "pattern"
    GUARDRAIL = "guardrail"
    COVERAGE = "coverage"
    DEPENDENCY = "dependency"


@dataclass
class Finding:
    """Een genormaliseerde audit finding.

    Wordt geproduceerd door check modules en geconsumeerd door
    de scoring engine, dashboard, rapport generator en spec generator.
    """

    check_id: str
    title: str
    description: str
    severity: Severity
    category: Category
    file: str = ""
    line: int = 0
    function_name: str = ""
    app: str = ""  # Wordt ingevuld door de orchestrator via app mapping
    code_sample: str = ""
    auto_fixable: bool = False
    metadata: dict[str, str | int | float | bool] = field(default_factory=dict)

    @property
    def dedup_key(self) -> str:
        """Sleutel voor deduplicatie. Functienaam-eerst, regelnummer als fallback."""
        if self.function_name:
            return f"{self.check_id}:{self.file}:{self.function_name}"
        return f"{self.check_id}:{self.file}:{self.line}"


@dataclass
class CheckMeta:
    """Metadata voor een check module in de registry."""

    id: str
    name: str
    version: str
    weight: float
    category: Category
    auto_fixable: bool = False
    description: str = ""


class CheckInterface(Protocol):
    """Interface die elke check module moet implementeren."""

    meta: CheckMeta

    def run(self, base_dir: Path, apps: list[str]) -> list[Finding]:
        """Draai de check en retourneer findings."""
        ...


# App mapping: bepaal app naam uit een bestandspad
# Eerste directory-component die in de app-lijst zit
def resolve_app(filepath: str, known_apps: list[str]) -> str:
    """Bepaal de app naam uit een bestandspad.

    Geeft het eerste pad-component dat in known_apps zit,
    of "unknown" als er geen match is.
    """
    parts = Path(filepath).parts
    for part in parts:
        if part in known_apps:
            return part
    return "unknown"
