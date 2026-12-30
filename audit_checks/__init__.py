"""SuperAudit check registry.

Elke check is een losse module in dit package met een `meta` en `run()`.
De registry discover alle modules automatisch.
"""

from __future__ import annotations

import hashlib
import importlib
import pkgutil
from pathlib import Path
from typing import Any

from .base import Category, CheckInterface, CheckMeta, Finding, Severity


class CheckRegistry:
    """Registry van alle beschikbare audit checks.

    Discover automatisch alle modules in het audit_checks/ package
    die een `meta` attribuut en `run()` functie hebben.
    """

    def __init__(self) -> None:
        self._checks: dict[str, CheckInterface] = {}

    def discover(self) -> None:
        """Discover alle check modules in het audit_checks package."""
        package_dir = Path(__file__).parent
        for info in pkgutil.iter_modules([str(package_dir)]):
            if info.name.startswith("_") or info.name == "base":
                continue
            module = importlib.import_module(f".{info.name}", package=__package__)
            if hasattr(module, "meta") and hasattr(module, "run"):
                self._checks[module.meta.id] = module

    @property
    def checks(self) -> dict[str, CheckInterface]:
        return dict(self._checks)

    @property
    def version(self) -> str:
        """Bereken audit engine versie uit check registry.

        Hash van alle check-ids + versions + weights.
        Verandert automatisch als checks toegevoegd/verwijderd/hergewogen worden.
        """
        parts = sorted(
            f"{check.meta.id}:{check.meta.version}:{check.meta.weight}"
            for check in self._checks.values()
        )
        content = "|".join(parts)
        return hashlib.sha256(content.encode()).hexdigest()[:8]

    @property
    def version_label(self) -> str:
        """Menselijk leesbare versie: aantal checks + hash."""
        return f"{len(self._checks)}.{self.version}"

    def run_all(self, base_dir: Path, apps: list[str]) -> dict[str, list[Finding]]:
        """Draai alle checks en retourneer findings per check_id."""
        results: dict[str, list[Finding]] = {}
        for check_id, check in self._checks.items():
            try:
                findings = check.run(base_dir, apps)
                results[check_id] = findings
            except Exception as e:
                results[check_id] = [
                    Finding(
                        check_id=check_id,
                        title=f"Check {check_id} failed",
                        description=str(e)[:500],
                        severity=Severity.INFO,
                        category=check.meta.category,
                    )
                ]
        return results

    def get_weights(self) -> dict[str, float]:
        """Retourneer weights per check_id voor score-berekening."""
        return {cid: c.meta.weight for cid, c in self._checks.items()}

    def get_meta(self) -> dict[str, dict[str, Any]]:
        """Retourneer metadata per check voor opslag in AuditTrend."""
        return {
            cid: {
                "id": c.meta.id,
                "name": c.meta.name,
                "version": c.meta.version,
                "weight": c.meta.weight,
                "category": c.meta.category.value,
                "auto_fixable": c.meta.auto_fixable,
            }
            for cid, c in self._checks.items()
        }


# Singleton registry
registry = CheckRegistry()


def get_registry() -> CheckRegistry:
    """Haal de registry op, discover checks als dat nog niet gebeurd is."""
    if not registry.checks:
        registry.discover()
    return registry
