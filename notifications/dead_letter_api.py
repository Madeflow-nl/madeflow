"""DRF-laag voor de dead-letter-resend (mail-queue nooit-kwijt COMMIT_5a).

POST /notifications/dead-letter/<failed_id>/resend/ - zet een niet-verzonden mail
opnieuw in de wachtrij. Minimaal ROLE_EMPLOYEE, tenant-scoped via
`FailedOutboundEmail.objects.for_tenant` (404 zodra de dead-letter van een andere
tenant is). Geen body: de id zit in de URL.
"""

from __future__ import annotations

from typing import Any

from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from core.models import TenantStaff
from core.permissions import RolePermission
from notifications.models import FailedOutboundEmail
from notifications.services.dead_letter_resend import (
    DeadLetterResendNotAllowed,
    resend_block_reason,
    resend_dead_letter,
)


class ResendDeadLetterSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor de dead-letter-resend (nette 400 bij een geblokkeerde resend).

    Geen body-velden - de validatie draait op het `failed`-object uit de context,
    via dezelfde `resend_block_reason` die de service fail-closed herhaalt.
    """

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        failed = self.context.get("failed")
        if failed is None:
            raise serializers.ValidationError(
                {"non_field_errors": "Dead-letter ontbreekt in serializer-context."}
            )
        blocker = resend_block_reason(failed)
        if blocker is not None:
            raise serializers.ValidationError({"detail": blocker})
        return attrs


class ResendDeadLetterView(APIView):  # type: ignore[misc]
    """POST om een niet-verzonden mail opnieuw in de wachtrij te zetten."""

    permission_classes = [IsAuthenticated, RolePermission]
    required_role = TenantStaff.ROLE_EMPLOYEE

    def post(self, request: Request, failed_id: int) -> Response:
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response(
                {"detail": "De bakkerij ontbreekt."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        failed = get_object_or_404(FailedOutboundEmail.objects.for_tenant(tenant), pk=failed_id)

        serializer = ResendDeadLetterSerializer(data={}, context={"failed": failed})
        serializer.is_valid(raise_exception=True)

        try:
            resend_dead_letter(failed, actor=request.user, request=request)
        except DeadLetterResendNotAllowed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response({"status": "ok", "failed_id": failed.pk})
