"""DRF views voor order-mail acties (Laag 2 van mail-communicatiesysteem).

ResendOrderEmailView: POST /orders/<order_id>/resend-email/. Minimaal
ROLE_EMPLOYEE, tenant-scoped via Order.objects.for_tenant. Body: {"email_type": ...}.
"""

from __future__ import annotations

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from core.models import TenantStaff
from core.permissions import RolePermission
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY
from notifications.services.resend import ResendNotAllowed, resend_order_email
from orders.api.order_email_serializers import ResendOrderEmailSerializer
from orders.models import Order


class ResendOrderEmailView(APIView):  # type: ignore[misc]
    """POST om een order-mail opnieuw te versturen.

    Permissions: authenticated + minimaal ROLE_EMPLOYEE. Tenant-scope via
    Order.objects.for_tenant zorgt dat een 404 valt zodra de order van een
    andere tenant is.
    """

    permission_classes = [IsAuthenticated, RolePermission]
    required_role = TenantStaff.ROLE_EMPLOYEE

    def post(self, request: Request, order_id: int) -> Response:
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response(
                {"detail": "De bakkerij ontbreekt."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        order = get_object_or_404(Order.objects.for_tenant(tenant), pk=order_id)

        serializer = ResendOrderEmailSerializer(
            data=request.data, context={"order": order, "request": request}
        )
        serializer.is_valid(raise_exception=True)
        email_type: str = serializer.validated_data["email_type"]

        try:
            success = resend_order_email(order, email_type, actor=request.user, request=request)
        except ResendNotAllowed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if not success:
            return Response(
                {"detail": "Versturen mislukt. Probeer het later opnieuw."},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        # `via` stuurt de toast-copy: gequeuede types ("in de wachtrij gezet")
        # vs. de directe weg ("opnieuw verstuurd"). Spiegelt de routing in
        # resend_order_email zodat de melding eerlijk klopt met wat er gebeurde.
        via = "queue" if email_type in MAIL_TYPE_REGISTRY else "direct"
        return Response({"status": "ok", "email_type": email_type, "via": via})
