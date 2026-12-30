"""Management command: verifieer boekhoudkundige integriteit per tenant."""

from __future__ import annotations

import json
import signal
from typing import Any

from django.apps import apps
from django.core.management.base import BaseCommand

from core.models import Tenant


class Command(BaseCommand):
    help = "Verifieer boekhoudkundige integriteit per tenant"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._timed_out = False

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--tenant", type=str, help="Alleen deze tenant (slug)")
        parser.add_argument("--fix", action="store_true", help="Fix automatisch fixbare problemen")
        parser.add_argument("--quiet", action="store_true", help="Alleen fouten tonen")
        parser.add_argument("--json", action="store_true", help="Output als JSON")
        parser.add_argument("--max-runtime", type=int, default=300, help="Max runtime in seconden")

    def handle(self, *args: Any, **options: Any) -> str | None:
        from orders.services.integrity import run_checks_for_tenant, run_fixes_for_tenant

        tenant_slug = options.get("tenant")
        do_fix = options.get("fix", False)
        quiet = options.get("quiet", False)
        json_output = options.get("json", False)
        max_runtime = options.get("max_runtime", 300)

        # Timeout via SIGALRM
        def _timeout_handler(signum: int, frame: Any) -> None:
            self._timed_out = True

        try:
            signal.signal(signal.SIGALRM, _timeout_handler)
            signal.alarm(max_runtime)
        except (ValueError, AttributeError):
            pass  # Windows / non-main thread

        tenants = Tenant.objects.all().order_by("name")
        if tenant_slug:
            tenants = tenants.filter(slug=tenant_slug)

        all_results: list[dict[str, Any]] = []
        has_problems = False

        for tenant in tenants:
            if self._timed_out:
                self.stderr.write(f"Timeout na {max_runtime}s — gestopt.")
                break

            results = run_checks_for_tenant(tenant)

            if do_fix:
                fixes = run_fixes_for_tenant(tenant)
                if fixes:
                    results = run_checks_for_tenant(tenant)  # re-check after fix

            tenant_data: dict[str, Any] = {
                "tenant": tenant.slug,
                "checks": [],
            }

            for r in results:
                if r.status in ("fail", "warn"):
                    has_problems = True

                if quiet and r.status == "ok":
                    continue

                check_data = {
                    "check_id": r.check_id,
                    "status": r.status,
                    "label": r.label,
                    "message": r.message,
                    "detail_count": r.detail_count,
                }
                tenant_data["checks"].append(check_data)

                if not json_output:
                    icon = {"ok": ".", "fail": "X", "warn": "!", "info": "i"}.get(r.status, "?")
                    self.stdout.write(f"  [{icon}] {r.check_id}: {r.message}")

            all_results.append(tenant_data)

            if not json_output:
                ok_count = sum(1 for r in results if r.status == "ok")
                total = len(results)
                self.stdout.write(f"{tenant.name}: {ok_count}/{total} OK")

        try:
            signal.alarm(0)
        except (ValueError, AttributeError):
            pass

        if json_output:
            self.stdout.write(json.dumps(all_results, indent=2, ensure_ascii=False))

        # Permanente trend-snapshot
        self._save_trend(all_results, tenants)

        if has_problems:
            return "1"  # exit code indication
        return None

    @staticmethod
    def _save_trend(all_results: list[dict[str, Any]], tenants: Any) -> None:
        """Sla dagelijkse kerngetallen op in AuditTrend (permanent).

        AuditTrend hoort bij de private app platform_admin; zonder die app geen trend.
        """
        if not apps.is_installed("platform_admin"):
            return
        from datetime import date

        from platform_admin.models import AuditTrend

        total_ok = 0
        total_warn = 0
        total_fail = 0
        total_info = 0
        tenants_clean = 0

        for tenant_data in all_results:
            tenant_fail = False
            tenant_warn = False
            for check in tenant_data.get("checks", []):
                status = check.get("status", "")
                if status == "ok":
                    total_ok += 1
                elif status == "warn":
                    total_warn += 1
                    tenant_warn = True
                elif status == "fail":
                    total_fail += 1
                    tenant_fail = True
                elif status == "info":
                    total_info += 1
            if not tenant_fail and not tenant_warn:
                tenants_clean += 1

        total_checks = total_ok + total_warn + total_fail + total_info
        score = round((total_ok + total_info) / total_checks * 100) if total_checks > 0 else 0

        AuditTrend.objects.update_or_create(
            date=date.today(),
            audit_type="integrity",
            defaults={
                "score": score,
                "metrics": {
                    "tenants_checked": len(all_results),
                    "total_ok": total_ok,
                    "total_warn": total_warn,
                    "total_fail": total_fail,
                    "total_info": total_info,
                    "tenants_clean": tenants_clean,
                    "total_checks": total_checks,
                },
            },
        )
