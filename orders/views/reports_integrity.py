"""Rapportage integriteits-checks: dashboard, run-trigger, status-poll."""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST

from core.mixins import role_required
from core.models import TenantStaff
from orders.models import IntegrityCheckResult, IntegrityCheckRun


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def reports_integrity(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    checks = IntegrityCheckResult.objects.filter(tenant=tenant).order_by("check_id")
    total = checks.count()
    ok_count = checks.filter(status="ok").count()
    fail_count = checks.filter(status="fail").count()
    warn_count = checks.filter(status="warn").count()
    info_count = checks.filter(status="info").count()
    passing = ok_count + info_count
    score = round(passing / total * 100) if total > 0 else 0
    last_run = checks.order_by("-checked_at").first()
    last_clean = checks.filter(status="ok").order_by("-checked_at").first()
    history = IntegrityCheckRun.objects.filter(tenant=tenant)[:30]

    return render(
        request,
        "orders/reports_integrity.html",
        {
            "checks": checks,
            "total": total,
            "ok_count": ok_count,
            "fail_count": fail_count,
            "warn_count": warn_count,
            "info_count": info_count,
            "score": score,
            "last_run": last_run,
            "last_clean": last_clean,
            "history": history,
        },
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def reports_integrity_run(request: HttpRequest) -> JsonResponse:
    import threading

    from orders.services.integrity import run_checks_for_tenant

    tenant = request.tenant  # type: ignore[attr-defined]
    thread = threading.Thread(target=run_checks_for_tenant, args=(tenant,), daemon=True)
    thread.start()
    return JsonResponse({"status": "started"})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def reports_integrity_status(request: HttpRequest) -> JsonResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    since = request.GET.get("since", "")
    last = IntegrityCheckResult.objects.filter(tenant=tenant).order_by("-checked_at").first()
    finished = bool(last and since and last.checked_at.isoformat() > since)
    return JsonResponse({"finished": finished})
