"""Endpoint: keuzes van een tafelregel wijzigen (PLAN_KEUZELIJSTEN COMMIT_28).

Alleen HTTP; de regels staan in ``kassa.services.tafel_keuzes``.
"""

from __future__ import annotations

import json
from typing import Any, cast

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods

from core.mixins import role_required
from core.models import TenantStaff
from kassa.serializers import TableLineKeuzesSerializer
from kassa.services.tafel_keuzes import wijzig_tafelregel_keuzes
from kassa.services.tafelplan import TableError


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_line_keuzes(request: HttpRequest) -> JsonResponse:
    """Vervang de keuzes van één regel van een lopende tafel."""
    try:
        data = TableLineKeuzesSerializer(data=json.loads(request.body or b"{}"))
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)
    if not data.is_valid():
        return JsonResponse({"detail": data.errors}, status=400)
    v = data.validated_data
    try:
        uit = wijzig_tafelregel_keuzes(
            tenant=request.tenant,  # type: ignore[attr-defined]
            actor=cast("Any", request.user),
            table_id=v["table_id"],
            line_id=v["line_id"],
            keuzes=[dict(k) for k in v["keuzes"]],
            idempotency_key=v["idempotency_key"],
        )
    except TableError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    return JsonResponse(uit)
