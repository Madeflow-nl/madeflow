"""API-acties voor de eenmalige extra regel op een vaste bestelling.

Eigen module zodat `views.py` niet meegroeit (ADR-0007). Alleen HTTP en binding:
de serializer valideert de invoer, `services/extra_lines.py` doet het werk en
weigert fail-closed, ook als een aanroeper deze laag overslaat.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.utils.translation import gettext as _
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core.models.audit_log import ActorType
from recurring_orders.models import ScheduleExtraLine
from recurring_orders.permissions import OwnsScheduleOrTenantStaff
from recurring_orders.serializers_extra import ExtraLineCreateSerializer, ExtraLineReadSerializer
from recurring_orders.services.extra_lines import (
    ExtraLineConsumedError,
    InvalidExtraQuantityError,
    ProductNietLeverbaarError,
    add_extra_line,
    remove_extra_line,
)
from recurring_orders.services.template_edit import (
    CapacityExceededError,
    InactiveScheduleError,
    InvalidProductForTemplateError,
)

if TYPE_CHECKING:
    from rest_framework.request import Request


class ExtraLineActionsMixin:
    """Eenmalig een product klaarzetten voor de eerstvolgende run, of weer weghalen."""

    @action(
        detail=True,
        methods=["post"],
        url_path="extra-lines",
        permission_classes=[IsAuthenticated, OwnsScheduleOrTenantStaff],
    )  # type: ignore[untyped-decorator]
    def add_extra(self, request: Request, pk: int | None = None) -> Response:
        """Zet een product één keer klaar bij de eerstvolgende afhaal."""
        schedule = self.get_object()  # type: ignore[attr-defined]
        serializer = ExtraLineCreateSerializer(
            data=request.data, context={"tenant": getattr(request, "tenant", None)}
        )
        serializer.is_valid(raise_exception=True)

        actor_type = (
            ActorType.STAFF
            if self._is_staff(request)  # type: ignore[attr-defined]
            else ActorType.CUSTOMER
        )
        try:
            extra = add_extra_line(
                schedule,
                serializer.product(),
                serializer.validated_data["quantity"],
                actor_user=request.user,
                actor_type=actor_type,
            )
        except InactiveScheduleError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except (
            InvalidProductForTemplateError,
            InvalidExtraQuantityError,
            CapacityExceededError,
            ProductNietLeverbaarError,
        ) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(ExtraLineReadSerializer(extra).data, status=status.HTTP_201_CREATED)

    @action(
        detail=True,
        methods=["delete"],
        url_path=r"extra-lines/(?P<extra_id>\d+)",
        permission_classes=[IsAuthenticated, OwnsScheduleOrTenantStaff],
    )  # type: ignore[untyped-decorator]
    def remove_extra(
        self, request: Request, pk: int | None = None, extra_id: str | None = None
    ) -> Response:
        """Haal een klaargezette extra weer weg.

        De extra wordt binnen het schedule uit de URL gezocht, nooit op id alleen:
        een extra van een andere afspraak of tenant bestaat hier niet (404).
        """
        schedule = self.get_object()  # type: ignore[attr-defined]
        # Bewust binnen alle regels van dit schedule zoeken, niet alleen de open:
        # een regel die de generator net verbruikte bestaat wel degelijk en staat
        # op de bestelling. "Bestaat niet meer" zou dan liegen tegen een klant die
        # het product straks betaalt.
        extra = (
            ScheduleExtraLine.objects.for_tenant(schedule.tenant)
            .filter(schedule=schedule, pk=extra_id)
            .first()
            if extra_id is not None
            else None
        )
        if extra is None:
            return Response(
                {"detail": _("Deze eenmalige regel bestaat niet (meer).")},
                status=status.HTTP_404_NOT_FOUND,
            )

        actor_type = (
            ActorType.STAFF
            if self._is_staff(request)  # type: ignore[attr-defined]
            else ActorType.CUSTOMER
        )
        try:
            remove_extra_line(extra, actor_user=request.user, actor_type=actor_type)
        except ExtraLineConsumedError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(status=status.HTTP_204_NO_CONTENT)
