"""Invoice PDF download view."""

from __future__ import annotations

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.clickjacking import xframe_options_sameorigin

from core.logging import get_logger
from core.mixins import BackofficeLoginRequiredMixin, RoleRequiredMixin
from core.models import TenantStaff
from orders.models import Invoice, Order
from orders.services.invoice_pdf_render import render_invoice_pdf

logger = get_logger(__name__)


@method_decorator(xframe_options_sameorigin, name="dispatch")
class InvoiceDownloadView(BackofficeLoginRequiredMixin, RoleRequiredMixin, View):
    """Download factuur PDF voor een order.

    - Heeft de order een factuur: toon die.
    - Heeft hij er geen: melding en terug naar de bestelling. Deze view maakt
      nooit een factuur aan; dat doet ``create_invoice_view`` (POST).
    """

    required_role = TenantStaff.ROLE_OWNER

    def get(self, request: HttpRequest, order_id: int) -> HttpResponse:
        tenant = request.tenant  # type: ignore[attr-defined]
        order = get_object_or_404(Order.objects.for_tenant(tenant), pk=order_id)

        # Een GET leest alleen. Aanmaken haalt de bestelling uit de dagomzet en hoort
        # daarom een bewuste actie te zijn ("Factuur aanmaken", POST).
        invoice = order.invoice
        if invoice is None:
            messages.info(request, "Deze bestelling heeft nog geen factuur. Maak hem eerst aan.")
            return redirect("orders:detail", order_id=order_id)

        # Context bouwen + PDF genereren
        try:
            pdf_bytes = render_invoice_pdf(invoice)
        except Exception as e:
            logger.error(
                "invoice_pdf_generation_failed",
                invoice_number=invoice.invoice_number,
                error=str(e),
                exc_info=True,
            )
            messages.error(request, "Fout bij genereren factuur PDF.")
            return redirect("orders:detail", order_id=order_id)

        filename = f"factuur-{invoice.invoice_number}.pdf"
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{filename}"'
        return response


@method_decorator(xframe_options_sameorigin, name="dispatch")
class InvoicePdfView(BackofficeLoginRequiredMixin, RoleRequiredMixin, View):
    """Download PDF voor een factuur via invoice_id.

    Gebruikt voor creditfacturen (geen gekoppelde order) en als
    directe download voor reguliere facturen.
    """

    required_role = TenantStaff.ROLE_OWNER

    def get(self, request: HttpRequest, invoice_id: int) -> HttpResponse:
        tenant = request.tenant  # type: ignore[attr-defined]
        invoice = get_object_or_404(Invoice, pk=invoice_id, tenant=tenant)

        # Gebruik opgeslagen PDF als beschikbaar
        if invoice.pdf_file:
            pdf_bytes = invoice.pdf_file.read()
        else:
            try:
                pdf_bytes = render_invoice_pdf(invoice)
            except Exception as e:
                logger.error(
                    "invoice_pdf_generation_failed",
                    invoice_number=invoice.invoice_number,
                    error=str(e),
                    exc_info=True,
                )
                messages.error(request, "Fout bij genereren PDF.")
                return redirect("orders:invoice_detail", invoice_id=invoice_id)

        prefix = "creditfactuur" if invoice.is_credit_note else "factuur"
        filename = f"{prefix}-{invoice.invoice_number}.pdf"
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{filename}"'
        return response
