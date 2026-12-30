"""Invoice list page view."""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from core.mixins import role_required
from core.models import TenantStaff


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def invoice_list(request: HttpRequest) -> HttpResponse:
    """Render the invoice list page (data loaded via API)."""
    return render(request, "orders/invoice_list.html")
