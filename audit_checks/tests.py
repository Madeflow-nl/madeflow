"""Tests voor het SuperAudit check systeem.

Test de check registry, Finding dataclass, per-app scoring,
en individuele check modules.
"""

from __future__ import annotations

from pathlib import Path

from django.test import TestCase

from audit_checks import CheckRegistry, get_registry
from audit_checks.base import Category, Finding, Severity, resolve_app
from core.test_base import vereist_app


class FindingTests(TestCase):
    """Tests voor de Finding dataclass."""

    def test_dedup_key_with_function_name(self) -> None:
        f = Finding(
            check_id="ruff_security:S603",
            title="test",
            description="test",
            severity=Severity.HIGH,
            category=Category.SECURITY,
            file="orders/views.py",
            line=42,
            function_name="order_list",
        )
        self.assertEqual(f.dedup_key, "ruff_security:S603:orders/views.py:order_list")

    def test_dedup_key_without_function_name(self) -> None:
        f = Finding(
            check_id="pattern:safe_filter",
            title="test",
            description="test",
            severity=Severity.MEDIUM,
            category=Category.PATTERN,
            file="templates/orders/detail.html",
            line=55,
        )
        self.assertEqual(f.dedup_key, "pattern:safe_filter:templates/orders/detail.html:55")

    def test_dedup_key_prefers_function_over_line(self) -> None:
        """Functienaam is stabieler dan regelnummer bij code-wijzigingen."""
        f = Finding(
            check_id="radon:D",
            title="test",
            description="test",
            severity=Severity.MEDIUM,
            category=Category.COMPLEXITY,
            file="orders/services/order_split.py",
            line=100,
            function_name="split_order",
        )
        self.assertNotIn("100", f.dedup_key)
        self.assertIn("split_order", f.dedup_key)


class ResolveAppTests(TestCase):
    """Tests voor app name resolution uit bestandspaden."""

    def setUp(self) -> None:
        self.apps = ["orders", "payments", "core", "shop"]

    def test_simple_path(self) -> None:
        self.assertEqual(resolve_app("orders/views.py", self.apps), "orders")

    def test_nested_path(self) -> None:
        self.assertEqual(resolve_app("orders/services/order_split.py", self.apps), "orders")

    def test_template_path(self) -> None:
        self.assertEqual(resolve_app("templates/shop/checkout.html", self.apps), "shop")

    def test_unknown_path(self) -> None:
        self.assertEqual(resolve_app("docs/README.md", self.apps), "unknown")

    def test_empty_path(self) -> None:
        self.assertEqual(resolve_app("", self.apps), "unknown")


class CheckRegistryTests(TestCase):
    """Tests voor de check registry en autodiscovery."""

    def test_discover_finds_all_checks(self) -> None:
        registry = CheckRegistry()
        registry.discover()
        expected = {"patterns", "guardrails", "ruff_security", "radon_complexity", "trivy_vulns"}
        self.assertEqual(set(registry.checks.keys()), expected)

    def test_version_is_deterministic(self) -> None:
        r1 = CheckRegistry()
        r1.discover()
        r2 = CheckRegistry()
        r2.discover()
        self.assertEqual(r1.version, r2.version)

    def test_version_label_format(self) -> None:
        registry = CheckRegistry()
        registry.discover()
        label = registry.version_label
        # Format: "5.abcd1234"
        parts = label.split(".")
        self.assertEqual(parts[0], "5")  # 5 checks
        self.assertEqual(len(parts[1]), 8)  # 8-char hash

    def test_get_weights_returns_all_checks(self) -> None:
        registry = CheckRegistry()
        registry.discover()
        weights = registry.get_weights()
        self.assertEqual(len(weights), 5)
        for weight in weights.values():
            self.assertIsInstance(weight, float)

    def test_get_meta_contains_required_fields(self) -> None:
        registry = CheckRegistry()
        registry.discover()
        meta = registry.get_meta()
        for _check_id, info in meta.items():
            self.assertIn("id", info)
            self.assertIn("version", info)
            self.assertIn("weight", info)
            self.assertIn("category", info)

    def test_get_registry_singleton(self) -> None:
        r1 = get_registry()
        r2 = get_registry()
        self.assertEqual(r1.version, r2.version)


class PatternsCheckTests(TestCase):
    """Tests voor de patterns check module."""

    def test_run_returns_findings(self) -> None:
        from audit_checks.patterns import run

        base_dir = Path(__file__).resolve().parent.parent
        findings = run(base_dir, ["orders", "core", "shop"])
        # Er zijn altijd patronen in de codebase
        self.assertIsInstance(findings, list)
        for f in findings:
            self.assertIsInstance(f, Finding)
            self.assertEqual(f.category, Category.PATTERN)

    def test_findings_have_app(self) -> None:
        from audit_checks.patterns import run

        base_dir = Path(__file__).resolve().parent.parent
        findings = run(base_dir, ["orders", "core", "shop", "templates"])
        app_findings = [f for f in findings if f.app != "unknown"]
        # Minstens sommige findings moeten aan een app gekoppeld zijn
        if findings:
            self.assertGreater(len(app_findings), 0)


class GuardrailsCheckTests(TestCase):
    """Tests voor de guardrails check module."""

    def test_run_returns_findings(self) -> None:
        from audit_checks.guardrails import run

        base_dir = Path(__file__).resolve().parent.parent
        findings = run(base_dir, ["core", "orders"])
        self.assertIsInstance(findings, list)
        for f in findings:
            self.assertIsInstance(f, Finding)
            self.assertEqual(f.category, Category.GUARDRAIL)


@vereist_app("platform_admin")
class ScoreCalculationTests(TestCase):
    """Tests voor score-berekening."""

    def test_no_findings_gives_100(self) -> None:
        from platform_admin.management.commands.run_code_audit import Command

        cmd = Command()
        registry = get_registry()
        score = cmd._calculate_overall_score([], registry)
        self.assertEqual(score, 100)

    def test_critical_finding_reduces_score_most(self) -> None:
        from platform_admin.management.commands.run_code_audit import Command

        cmd = Command()
        registry = get_registry()

        critical = [
            Finding(
                check_id="patterns:redirect_unchecked",
                title="test",
                description="test",
                severity=Severity.CRITICAL,
                category=Category.PATTERN,
            )
        ]
        low = [
            Finding(
                check_id="patterns:safe_filter",
                title="test",
                description="test",
                severity=Severity.LOW,
                category=Category.PATTERN,
            )
        ]

        score_critical = cmd._calculate_overall_score(critical, registry)
        score_low = cmd._calculate_overall_score(low, registry)
        self.assertLess(score_critical, score_low)

    def test_score_never_below_zero(self) -> None:
        """Zelfs met extreme findings blijft score >= 0."""
        from platform_admin.management.commands.run_code_audit import Command

        cmd = Command()
        registry = get_registry()

        # Maak findings over meerdere checks zodat de log-demping niet alles absorbeert
        many_findings = []
        for i in range(100):
            many_findings.append(
                Finding(
                    check_id=f"check_{i}:test",
                    title="test",
                    description="test",
                    severity=Severity.CRITICAL,
                    category=Category.PATTERN,
                )
            )
        score = cmd._calculate_overall_score(many_findings, registry)
        self.assertGreaterEqual(score, 0)

    def test_score_never_above_100(self) -> None:
        from platform_admin.management.commands.run_code_audit import Command

        cmd = Command()
        registry = get_registry()
        score = cmd._calculate_overall_score([], registry)
        self.assertLessEqual(score, 100)
