"""Settings-API voor de BTCPay-koppelkaart (COMMIT_3): het test-endpoint.

Patroon ``mollie_test_connection`` (views_mollie_oauth): owner-only,
parameterloze actie-POST (geen user-input, dus geen Form), JSON-antwoord voor
de toast op de card. De webhook-ontvanger komt apart in COMMIT_4.
"""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext
from django.views.decorators.http import require_POST

from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from payments.models import TenantPaymentSettings
from payments.services_btcpay import verify_btcpay_credentials

logger = get_logger(__name__)


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def btcpay_test_connection(request: HttpRequest) -> JsonResponse:
    """Test de opgeslagen BTCPay-koppeling met een lichte store-GET.

    Fail-closed: geen (complete) config of een niet-werkende key geeft
    ``success: False`` met een korte reden; er wordt niets gewijzigd.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    settings, _ = TenantPaymentSettings.objects.get_or_create(tenant=tenant)
    if not settings.btcpay_configured:
        return JsonResponse(
            {"success": False, "error": gettext("Geen BTCPay-koppeling ingesteld.")}
        )
    if not verify_btcpay_credentials(
        settings.btcpay_server_url, settings.btcpay_store_id, settings.btcpay_api_key
    ):
        logger.warning("btcpay_test_connection_failed", tenant=tenant.pk)
        return JsonResponse({"success": False, "error": gettext("Verbinding mislukt.")})
    return JsonResponse({"success": True})
