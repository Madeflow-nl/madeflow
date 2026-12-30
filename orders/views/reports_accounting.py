"""Rapportage boekhouding-flows: sync naar provider, export-CSV, dag-overzicht."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Sum
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core.mixins import role_required
from core.models import TenantStaff
from orders.forms import AccountingSyncForm
from orders.models import AccountingConfig, Invoice

from .reports_page import _get_date_range


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def reports_sync_to_accounting(request: HttpRequest) -> JsonResponse:
    """Sync unsent invoices in the selected period to the accounting provider."""
    from orders.services.accounting_sync import get_accounting_config, sync_invoice

    tenant = request.tenant  # type: ignore[attr-defined]
    config = get_accounting_config(tenant)
    if not config:
        return JsonResponse({"error": _("Geen actieve boekhoudkoppeling")}, status=400)

    sync_form = AccountingSyncForm(request.POST, tenant=tenant)
    if not sync_form.is_valid():
        return JsonResponse({"error": _("Ongeldige invoer")}, status=400)
    period = sync_form.cleaned_data.get("period") or "week"
    offset = sync_form.cleaned_data.get("offset") or 0
    date_from, date_to = _get_date_range(period, offset)

    invoices = Invoice.objects.filter(
        tenant=tenant,
        invoice_date__range=(date_from, date_to),
        sent_at__isnull=False,
    ).exclude(accounting_sync_status="synced")

    stats: dict[str, int] = {"total": 0, "synced": 0, "skipped": 0, "failed": 0}
    for invoice in invoices:
        stats["total"] += 1
        if invoice.accounting_external_id:
            stats["skipped"] += 1
            continue
        sync_invoice(invoice)
        invoice.refresh_from_db(fields=["accounting_sync_status"])
        if invoice.accounting_sync_status == "synced":
            stats["synced"] += 1
        else:
            stats["failed"] += 1

    # Dagomzet: genereer + sync
    from orders.models import DailyRevenue
    from orders.services.accounting_sync import sends_from_list, sync_daily_revenue
    from orders.services.daily_revenue import generate_daily_revenue_range

    # Nooit een dagomzet voor vandaag of later: de dag is nog niet voorbij. Een te vroege
    # dagomzet mist de latere orders van die dag voorgoed (wees-orders) en laat de nachtrun
    # denken dat hij bij is (koude blik 27 sep; vault bug-12).
    dr_date_to = min(date_to, timezone.localdate() - timedelta(days=1))
    if date_from <= dr_date_to:
        generate_daily_revenue_range(tenant, date_from, dr_date_to)

    dr_qs: Iterable[DailyRevenue]
    if sends_from_list(config):
        # Vanaf de lijst: eerst het vangnet (een net gemaakte rij heeft dan een regel), dan
        # kiest de lijst binnen de gekozen periode; met de knop doen ook weigeringen mee.
        from orders.services.accounting_delivery_state import rows_to_deliver
        from orders.services.accounting_entries import capture_entries

        capture_entries(tenant)
        dr_qs = rows_to_deliver(tenant, include_refused=True, date_range=(date_from, dr_date_to))
    else:
        dr_qs = DailyRevenue.objects.filter(
            tenant=tenant,
            date__range=(date_from, dr_date_to),
            accounting_sync_status__in=["pending", "failed"],
        )
    dr_stats: dict[str, int] = {"total": 0, "synced": 0, "failed": 0}
    for dr in dr_qs:
        dr_stats["total"] += 1
        stop = sync_daily_revenue(dr, origin="button", actor=request.user)
        dr.refresh_from_db(fields=["accounting_sync_status"])
        if dr.accounting_sync_status == "synced":
            dr_stats["synced"] += 1
        else:
            dr_stats["failed"] += 1
        if stop:
            # De rem of geen toegang: ook de knop gaat er niet langs.
            break

    # Betalingen op externe dagomzet-facturen (eigen spoor, ADR-0014): de knop herkanst
    # ook definitief mislukte betalingen, zodat er altijd een weg terug is.
    from orders.services.daily_revenue_payment_sync import retry_daily_revenue_payments

    dr_stats["payments_failed"] = retry_daily_revenue_payments(tenant, date_from, date_to)

    return JsonResponse({"stats": stats, "dr_stats": dr_stats})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def reports_accounting_export(request: HttpRequest) -> HttpResponse:
    """Download boekhoudexport CSV (facturen + dagomzet) in provider-formaat."""
    from orders.services.accounting_csv_export import generate_accounting_export

    tenant = request.tenant  # type: ignore[attr-defined]
    period = request.GET.get("period", "week")
    offset = int(request.GET.get("offset", "0"))
    date_from, date_to = _get_date_range(period, offset)

    # Format uit tenant, fallback naar AccountingConfig
    export_format = tenant.accounting_export_format
    if not export_format:
        try:
            config = tenant.accounting_config
            if config.is_active:
                export_format = config.provider
        except AccountingConfig.DoesNotExist:
            pass

    if not export_format:
        return JsonResponse({"error": _("Geen boekhoudpakket gekozen")}, status=400)

    if export_format == "moneybird":
        return JsonResponse(
            {"error": _("Moneybird ondersteunt geen CSV-import. Gebruik de API-koppeling.")},
            status=400,
        )

    try:
        csv_bytes = generate_accounting_export(tenant, date_from, date_to, provider=export_format)
    except ValueError as e:
        return JsonResponse({"error": str(e)}, status=400)

    ext = "csv"
    content_type = "text/csv"
    charset = "utf-8" if export_format == "exact" else "iso-8859-1"

    filename = f"boekhoudexport_{date_from}_{date_to}.{ext}"
    response = HttpResponse(csv_bytes, content_type=f"{content_type}; charset={charset}")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def reports_boekhouding_api(request: HttpRequest) -> JsonResponse:
    """API endpoint voor boekhouding tab: sync-status per dag."""
    from orders.models import DailyRevenue

    tenant = request.tenant  # type: ignore[attr-defined]
    period = request.GET.get("period", "week")
    offset = int(request.GET.get("offset", "0"))
    date_from, date_to = _get_date_range(period, offset)

    daily_revenues = (
        DailyRevenue.objects.filter(
            tenant=tenant,
            date__range=(date_from, date_to),
        )
        .select_related("location")
        .order_by("date")
    )

    items = []
    for dr in daily_revenues:
        items.append(
            {
                "id": dr.pk,
                "date": dr.date.isoformat(),
                "location": dr.location.name if dr.location else "Overig",
                "is_correction": dr.is_correction,
                "order_count": dr.order_count,
                "total_incl_vat": str(dr.total_incl_vat),
                "sync_status": dr.accounting_sync_status,
            }
        )

    # Factuurboekingen samenvatting
    invoice_summary = Invoice.objects.filter(
        tenant=tenant,
        invoice_date__range=(date_from, date_to),
        sent_at__isnull=False,
    ).aggregate(
        count=Count("id"),
        total=Sum("total_incl_vat"),
    )

    return JsonResponse(
        {
            "daily_revenues": items,
            "invoice_summary": {
                "count": invoice_summary["count"] or 0,
                "total": str(invoice_summary["total"] or "0.00"),
            },
        }
    )
