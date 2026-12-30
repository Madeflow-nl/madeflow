"""Tests voor de statische tenant-scoping check (``audit_checks/tenant_scoping``).

Test de CHECK zelf met inline code-snippets, niet de productiecode. De
acceptatielat zijn de twee net-gefixte IDOR-patronen (commit b675f905): die
MOETEN geflagd worden, terwijl ``Tenant.objects.all()`` en
``.for_tenant()``-queries dat NIET mogen.

Zie ``docs/features/tenant-scoping-guardrail.md`` voor de scope en grenzen.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from audit_checks.tenant_scoping import (
    EXPECTED_TENANT_MODEL_COUNT,
    PROJECT_ROOT,
    enforcement_enabled,
    scan_source,
    scan_tree,
    tenant_model_names,
)

# Modellen die de snippets gebruiken. In de echte run komt deze set uit
# tenant_model_names(); voor de unit-tests pinnen we een kleine vaste set zodat
# de assertions niet afhangen van de live model-registry. Tenant staat er
# bewust NIET in (zie test_does_not_flag_tenant_model).
_MODELS = {"CustomerAccount", "TenantStaff", "Order", "Product"}


class TenantScopingCheckTests(SimpleTestCase):
    """De negen acceptatie-asserties uit de commit-spec (stap 3)."""

    def test_flags_idor_pattern_1_get_without_tenant(self) -> None:
        """IDOR-patroon 1: token-lookup zonder tenant=."""
        source = (
            "CustomerAccount.objects.get(" "reminder_unsubscribe_token=token, is_active=True)\n"
        )
        violations = scan_source(source, _MODELS)
        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0].model, "CustomerAccount")
        self.assertEqual(violations[0].method, "get")

    def test_flags_idor_pattern_2_filter_update_without_tenant(self) -> None:
        """IDOR-patroon 2: invite-update zonder tenant-filter."""
        source = (
            "TenantStaff.objects.filter("
            "user=user, accepted_at__isnull=True).update(accepted_at=now)\n"
        )
        violations = scan_source(source, _MODELS)
        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0].model, "TenantStaff")
        self.assertEqual(violations[0].method, "filter")

    def test_passes_get_with_tenant_kwarg(self) -> None:
        """De gefixte variant met tenant= wordt doorgelaten."""
        source = (
            "CustomerAccount.objects.get("
            "reminder_unsubscribe_token=token, tenant=tenant, is_active=True)\n"
        )
        self.assertEqual(scan_source(source, _MODELS), [])

    def test_passes_for_tenant(self) -> None:
        """``.for_tenant(tenant)`` is een scoping-signaal."""
        source = "Order.objects.for_tenant(tenant)\n"
        self.assertEqual(scan_source(source, _MODELS), [])

    def test_passes_unscoped_manager_and_marker(self) -> None:
        """``.unscoped.all()`` en een ``# tenant-unscoped``-marker worden doorgelaten."""
        unscoped = "Order.unscoped.all()\n"
        self.assertEqual(scan_source(unscoped, _MODELS), [])

        marked = "Order.objects.all()  # tenant-unscoped: platform-admin overzicht\n"
        self.assertEqual(scan_source(marked, _MODELS), [])

    def test_passes_marker_on_line_above(self) -> None:
        """Een marker op de regel direct boven de query telt ook (lange regels)."""
        source = "# tenant-unscoped: bewust ongescoopt\nOrder.objects.all()\n"
        self.assertEqual(scan_source(source, _MODELS), [])

    def test_does_not_flag_tenant_model(self) -> None:
        """``Tenant.objects.all()`` is geen tenant-scoped model: geen violation."""
        source = "Tenant.objects.all()\n"
        # Tenant staat niet in _MODELS, dus mag nooit geflagd worden.
        self.assertEqual(scan_source(source, _MODELS), [])

    def test_does_not_flag_string_literal(self) -> None:
        """Een string die ``.objects.all()`` bevat is geen AST-call."""
        source = 'doc = "gebruik Order.objects.all() niet zonder tenant"\n'
        self.assertEqual(scan_source(source, _MODELS), [])

    def test_does_not_touch_reverse_relation(self) -> None:
        """Reverse-relatie ``order.lines.all()`` is geen ``.objects``-query."""
        source = "order.lines.all()\n"
        self.assertEqual(scan_source(source, _MODELS), [])


class TenantModelRegistryTests(SimpleTestCase):
    """De model-registry telt exact het verwachte aantal tenant-modellen."""

    def test_registry_count_is_pinned(self) -> None:
        """Een nieuw tenant-model laat deze test bewust falen (zie EXPECTED_*)."""
        self.assertEqual(len(tenant_model_names()), EXPECTED_TENANT_MODEL_COUNT)

    def test_registry_includes_idor_models_excludes_tenant(self) -> None:
        """De IDOR-modellen zitten erin, Tenant zelf niet."""
        names = tenant_model_names()
        self.assertIn("CustomerAccount", names)
        self.assertIn("TenantStaff", names)
        self.assertNotIn("Tenant", names)


class TenantScopingTreeExclusionTests(SimpleTestCase):
    """``scan_tree`` slaat tooling, admin, tests en migrations bewust over.

    Tooling (management commands, scripts, platform_admin) en Django-admin zijn
    per definitie cross-tenant en worden niet bewaakt; alleen klant-gerichte
    app-code wordt gescand. Test-of-test tegen een gecontroleerde tmp-tree.
    """

    _VIOLATION = "Order.objects.all()\n"

    def _write(self, root: Path, rel: str) -> None:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self._VIOLATION, encoding="utf-8")

    def test_flags_normal_app_file_but_skips_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Wel bewaakt: gewone app-code.
            self._write(root, "orders/views/order_detail.py")
            # Niet bewaakt: tooling, admin, tests, migrations.
            self._write(root, "orders/management/commands/cmd.py")
            self._write(root, "scripts/oneoff.py")
            self._write(root, "platform_admin/services/kpis.py")
            self._write(root, "orders/admin.py")
            self._write(root, "orders/tests/test_views.py")
            self._write(root, "orders/migrations/0001_initial.py")

            violations = scan_tree(root, {"Order"})

            self.assertEqual(len(violations), 1)
            self.assertEqual(violations[0].filename, "orders/views/order_detail.py")


class TenantScopingGateTests(SimpleTestCase):
    """De harde gate: de echte codebase mag geen ongemarkeerde violations hebben.

    Dit is het punt van de hele feature: zodra iemand een ongescoopte
    ``<TenantModel>.objects.<method>(...)`` toevoegt in bewaakte code, faalt
    deze test (en dus ``make check``). De escape ``TENANT_SCOPING_ENFORCE=0``
    degradeert de gate naar rapporteren voor een noodgeval/hotfix.
    """

    def test_codebase_has_no_unscoped_queries(self) -> None:
        if not enforcement_enabled():
            violations = scan_tree(PROJECT_ROOT, tenant_model_names())
            self.skipTest(
                f"TENANT_SCOPING_ENFORCE=0: gate gedegradeerd naar rapporteren "
                f"({len(violations)} violation(s), niet afgedwongen)."
            )
        violations = scan_tree(PROJECT_ROOT, tenant_model_names())
        if violations:
            listed = "\n".join(f"  {v}" for v in violations)
            self.fail(
                f"{len(violations)} ongescoopte tenant-quer(y/ies) in bewaakte code.\n"
                "Voeg tenant-scoping toe (.for_tenant(tenant) / tenant=) of markeer "
                "een bewust-veilig geval met `# tenant-unscoped: <reden>`. Zie "
                "docs/features/tenant-scoping-guardrail.md.\n" + listed
            )

    def test_gate_detects_prepared_violation(self) -> None:
        """Regressie-bewijs: de gate-scan vangt een bewust ongescoopte query."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            offending = root / "orders" / "views" / "leak.py"
            offending.parent.mkdir(parents=True, exist_ok=True)
            offending.write_text("Order.objects.filter(pk=pk)\n", encoding="utf-8")

            violations = scan_tree(root, {"Order"})

            self.assertEqual(len(violations), 1)
            self.assertEqual(violations[0].method, "filter")

    def test_escape_env_var_toggles_enforcement(self) -> None:
        """Default = enforce; alleen ``TENANT_SCOPING_ENFORCE=0`` degradeert."""
        with mock.patch.dict("os.environ", {}, clear=False):
            os.environ.pop("TENANT_SCOPING_ENFORCE", None)
            self.assertTrue(enforcement_enabled())
        with mock.patch.dict("os.environ", {"TENANT_SCOPING_ENFORCE": "1"}):
            self.assertTrue(enforcement_enabled())
        with mock.patch.dict("os.environ", {"TENANT_SCOPING_ENFORCE": "0"}):
            self.assertFalse(enforcement_enabled())
