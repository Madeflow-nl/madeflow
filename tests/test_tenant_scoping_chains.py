"""Regressies voor ORM-ketens die vóór hun filter beginnen."""

from __future__ import annotations

from django.test import SimpleTestCase

from audit_checks.tenant_scoping import scan_source


class TenantScopingChainTests(SimpleTestCase):
    def test_query_shaping_prefixes_require_tenant(self) -> None:
        for prefix in (
            'order_by("id")',
            'only("id")',
            'defer("description")',
            "distinct()",
            "reverse()",
            'using("default")',
            "alias(total=expression)",
        ):
            with self.subTest(prefix=prefix):
                source = f"Order.objects.{prefix}.filter(pk=pk)"
                violations = scan_source(source, {"Order"})
                self.assertEqual(len(violations), 1)
                self.assertEqual(violations[0].method, prefix.split("(")[0])
                self.assertEqual(
                    scan_source(source.replace("pk=pk", "pk=pk, tenant=tenant"), {"Order"}),
                    [],
                )

    def test_scope_before_or_after_query_shaping_is_preserved(self) -> None:
        for source in (
            'Order.objects.for_tenant(tenant).order_by("id")',
            'Order.objects.order_by("id").for_tenant(tenant)',
            'Order.objects.only("id").filter(tenant_id=tenant.pk)',
            'Order.objects.using("default").filter(tenant__slug=slug)',
            'Order.objects.order_by("id")  # tenant-unscoped: operator',
            'Order.unscoped.order_by("id")',
        ):
            with self.subTest(source=source):
                self.assertEqual(scan_source(source, {"Order"}), [])

    def test_custom_manager_contract_is_not_reinterpreted(self) -> None:
        self.assertEqual(
            scan_source('Order.objects.custom_scoped(tenant).order_by("id")', {"Order"}),
            [],
        )

    def test_select_prefetch_and_lock_prefixes_require_scope(self) -> None:
        for prefix in (
            'select_related("tenant")',
            'prefetch_related("lines")',
            "select_for_update()",
        ):
            with self.subTest(prefix=prefix):
                self.assertEqual(
                    len(scan_source(f"Order.objects.{prefix}.get(pk=pk)", {"Order"})), 1
                )
                self.assertEqual(
                    scan_source(f"Order.objects.{prefix}.get(pk=pk, tenant=tenant)", {"Order"}), []
                )

    def test_marker_before_multiline_assignment_is_bound_to_its_query(self) -> None:
        for assignment in ("query =", "query: object ="):
            source = f"# tenant-unscoped: gecontroleerde interne lookup\n{assignment} (\n    Order.objects.filter(pk=pk)\n)\n"
            self.assertEqual(scan_source(source, {"Order"}), [])
        source = "# tenant-unscoped: alleen de eerste query\nfirst = (Order.objects.all())\nsecond = Order.objects.all()\n"
        self.assertEqual(len(scan_source(source, {"Order"})), 1)

    def test_django_shortcut_scope_only_applies_to_its_lazy_first_argument(self) -> None:
        imported = "from django.shortcuts import get_object_or_404\n"
        self.assertEqual(
            scan_source(
                imported + "get_object_or_404(Order.objects.filter(pk=pk), tenant=tenant)",
                {"Order"},
            ),
            [],
        )
        for source in (
            "get_object_or_404(Order.objects.get(pk=pk), tenant=tenant)",
            "other(Order.objects.filter(pk=pk), tenant=tenant)",
            "get_object_or_404(other, value=Order.objects.all(), tenant=tenant)",
            "get_object_or_404(Order.objects.all(), owner=tenant)",
        ):
            with self.subTest(source=source):
                self.assertEqual(len(scan_source(imported + source, {"Order"})), 1)

    def test_rebound_shortcut_is_not_trusted(self) -> None:
        source = (
            "from django.shortcuts import get_object_or_404\n"
            "def view(get_object_or_404):\n"
            "    return get_object_or_404(Order.objects.all(), tenant=tenant)\n"
        )
        self.assertEqual(len(scan_source(source, {"Order"})), 1)

    def test_shortcut_import_from_another_module_or_scope_is_not_trusted(self) -> None:
        for source in (
            "from django.shortcuts import get_object_or_404\nfrom custom import get_object_or_404\nget_object_or_404(Order.objects.all(), tenant=tenant)",
            "def helper():\n    from django.shortcuts import get_object_or_404\nget_object_or_404(Order.objects.all(), tenant=tenant)",
        ):
            with self.subTest(source=source):
                self.assertEqual(len(scan_source(source, {"Order"})), 1)

    def test_trailing_marker_does_not_authorize_next_multiline_query(self) -> None:
        source = "first = Order.objects.all()  # tenant-unscoped: alleen eerste\nsecond = (\n    Order.objects.all()\n)\n"
        violations = scan_source(source, {"Order"})
        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0].line, 3)

    def test_relative_django_shortcut_import_is_not_trusted(self) -> None:
        source = "from .django.shortcuts import get_object_or_404\nget_object_or_404(Order.objects.all(), tenant=tenant)"
        self.assertEqual(len(scan_source(source, {"Order"})), 1)
