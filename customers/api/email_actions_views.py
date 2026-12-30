"""DRF views voor klant-email-acties (Laag 2 van mail-communicatiesysteem).

ReactivateCustomerEmailView: POST /customers/api/<customer_id>/reactivate-email/.
Minimaal ROLE_EMPLOYEE, tenant-scoped via Customer.objects.for_tenant. Geen body.
Fail-closed: bij suppression-fout krijgt de bakker een 502, geen flag-reset.
"""

from __future__ import annotations

from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from core.models import TenantStaff
from core.permissions import RolePermission
from customers.models import Customer
from notifications.services.resend import (
    ReactivateNotAllowed,
    reactivate_customer_email,
)


class ReactivateCustomerEmailView(APIView):  # type: ignore[misc]
    """POST om een als ongeldig gemarkeerd klant-email-adres te reactiveren.

    Verwijdert het adres uit de Mailgun-suppression-lijst en reset de
    ``email_invalid``-flag. Verstuurt niets. Geen body op het request: alleen
    de customer-id uit de URL. Fail-closed via de service.
    """

    permission_classes = [IsAuthenticated, RolePermission]
    required_role = TenantStaff.ROLE_EMPLOYEE

    def post(self, request: Request, customer_id: int) -> Response:
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response(
                {"detail": _("De bakkerij ontbreekt.")},
                status=status.HTTP_400_BAD_REQUEST,
            )
        customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)

        try:
            success = reactivate_customer_email(customer, actor=request.user, request=request)
        except ReactivateNotAllowed:
            return Response(
                {
                    "detail": _("Klant %(id)s heeft geen e-mailadres om te reactiveren")
                    % {"id": customer.id}
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not success:
            return Response(
                {"detail": _("Kon adres niet reactiveren bij Mailgun. Probeer het later opnieuw.")},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return Response({"email_invalid": False})
