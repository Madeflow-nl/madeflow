"""CSV boekhoudexport download view."""

from __future__ import annotations

import io
import zipfile

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from core.mixins import role_required
from core.models import TenantStaff
from orders.forms import AccountingExportForm
from orders.models import Invoice
from orders.services.accounting_csv_export import generate_debtors_csv, generate_journal_csv


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_export_page(request: HttpRequest) -> HttpResponse:
    """Export pagina met datumkiezer, of download bij POST."""
    tenant = request.tenant  # type: ignore[attr-defined]

    if request.method == "POST":
        export_form = AccountingExportForm(request.POST, tenant=tenant)
        if export_form.is_valid():
            date_from = export_form.cleaned_data["date_from"]
            date_to = export_form.cleaned_data["date_to"]
        else:
            today = timezone.localdate()
            date_from = today.replace(day=1)
            date_to = today

        invoices = Invoice.objects.filter(
            tenant=tenant,
            invoice_date__range=(date_from, date_to),
            sent_at__isnull=False,
        )

        journal_csv = generate_journal_csv(tenant, invoices)
        debtors_csv = generate_debtors_csv(tenant, invoices)

        # Build ZIP
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("BOEKINGEN.CSV", journal_csv)
            zf.writestr("KLANTEN.CSV", debtors_csv)
        zip_buffer.seek(0)

        filename = f"boekhoudexport_{date_from}_{date_to}.zip"
        response = HttpResponse(zip_buffer.getvalue(), content_type="application/zip")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    # GET: show export page
    today = timezone.localdate()
    default_from = today.replace(day=1)
    return render(
        request,
        "orders/accounting_export.html",
        {
            "default_from": default_from.isoformat(),
            "default_to": today.isoformat(),
        },
    )
