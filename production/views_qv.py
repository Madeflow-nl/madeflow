"""JSON-endpoints achter de dag-quickview van de productiematrix.

Afgesplitst van ``production/views.py`` (ADR-0007, bestandsgroei). Kopiëren van
extra's met voorbeeld, de lijst met dagen om van te kopiëren en wie een product
besteld heeft; zie
``docs/features/productie-quickview.md``.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timedelta

from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.http import HttpRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from core.mixins import role_required
from core.models import TenantStaff
from production.forms import CopyStockForm
from production.models import StockProduction
from production.services import copy_stock_production
from production.services.bestellers import bestellers_voor
from products.models import Product

# Hoe ver de lijst met dagen om van te kopiëren terugkijkt.
KOPIEER_DAGEN_TERUG = 14


def _fout(message: str, status: int = 400) -> JsonResponse:
    """Foutantwoord met ``message`` (dat leest de JS) en ``error`` (oude vorm)."""
    return JsonResponse({"success": False, "message": message, "error": message}, status=status)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_http_methods(["POST"])
def copy_stock_production_view(request: HttpRequest) -> JsonResponse:
    """Kopieer de extra's van een eerdere dag; met ``voorbeeld`` alleen laten zien."""
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return _fout(_("Ongeldige invoer."))
    tenant = request.tenant  # type: ignore[attr-defined]
    form = CopyStockForm(data, tenant=tenant)
    if not form.is_valid():
        eerste = next(iter(form.errors.values()))[0]
        return _fout(str(eerste))

    d = form.cleaned_data
    bron = d["source_date"]
    result = copy_stock_production(
        tenant,
        bron,
        d["target_date"],
        dry_run=d["voorbeeld"],
        actor=request.user,
        request=request,
    )
    if not result.regels:
        return JsonResponse(
            {
                "success": False,
                "message": _("Op %(datum)s staan geen extra's om te kopiëren.")
                % {"datum": bron.strftime("%d-%m-%Y")},
            }
        )
    return JsonResponse(
        {
            "success": True,
            "voorbeeld": d["voorbeeld"],
            "message": _("Extra's van %(datum)s gekopieerd.")
            % {"datum": bron.strftime("%d-%m-%Y")},
            "nieuw": result.copied,
            "overschreven": result.overwritten,
            "overgeslagen": result.skipped_archived,
            "gelijk": result.unchanged,
            "regels": [asdict(regel) for regel in result.regels],
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
def recent_stock_dates(request: HttpRequest) -> JsonResponse:
    """Dagen van de laatste twee weken tot en met vandaag met extra's, nieuwste eerst."""
    tenant = request.tenant  # type: ignore[attr-defined]
    vandaag = timezone.localdate()
    rows = (
        StockProduction.objects.for_tenant(tenant)
        .filter(
            production_date__gte=vandaag - timedelta(days=KOPIEER_DAGEN_TERUG),
            production_date__lte=vandaag,
        )
        .values("production_date")
        .annotate(count=Count("id"))
        .order_by("-production_date")
    )
    dates = [{"date": row["production_date"].isoformat(), "count": row["count"]} for row in rows]
    return JsonResponse({"dates": dates})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_http_methods(["GET"])
def bestellers_view(request: HttpRequest, date_str: str, pk: int) -> JsonResponse:
    """Wie heeft product *pk* op productiedag *date_str* besteld (uitklap in de QV)."""
    try:
        productiedag = datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        return _fout(_("Ongeldig datumformaat: %(datum)s") % {"datum": date_str})
    tenant = request.tenant  # type: ignore[attr-defined]
    product = get_object_or_404(Product.objects.for_tenant(tenant), pk=pk)
    bestellers = bestellers_voor(tenant, product, productiedag)
    return JsonResponse(
        {
            "product_id": product.pk,
            "datum": productiedag.isoformat(),
            "totaal": sum(b.aantal for b in bestellers),
            "bestellers": [asdict(b) for b in bestellers],
        }
    )
