"""Previews voor de bevestigingen op de kaart: welke levering raakt de knop.

Eigen module zodat `views.py` niet meegroeit (ADR-0007). Alleen HTTP: de inhoud
komt uit de services, de vorm uit `serializers_levering.py`. Een preview muteert
niets; de echte actie beslist bij de klik opnieuw.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from recurring_orders.permissions import OwnsScheduleOrTenantStaff
from recurring_orders.serializers_levering import SkipPreviewSerializer, StopPreviewSerializer
from recurring_orders.services.levering_preview import skip_preview, stop_preview

if TYPE_CHECKING:
    from rest_framework.request import Request

    from recurring_orders.models import OrderSchedule


def _klaarstaande_data(resultaat: Any) -> dict[str, Any]:
    """Wat Wijzig met de klaarstaande bestelling deed, voor de melding na Opslaan."""
    if resultaat is None:
        return {"klaarstaande": None}
    from recurring_orders.services.levering_preview import dag_datum_taal

    # Datum in de taal van het verzoek (61T010); `reden` is daar al in vertaald.
    return {
        "klaarstaande": {
            "order_number": resultaat.order.order_number or "",
            "datum_tekst": dag_datum_taal(resultaat.datum),
            "toegepast": resultaat.toegepast,
            "reden": resultaat.reden,
        }
    }


def _incl_vat(schedule: OrderSchedule) -> bool:
    """Bedragen zoals de klant ze op zijn kaart ziet (prijscategorie)."""
    categorie = getattr(schedule.customer, "price_category", None)
    return bool(categorie.display_incl_vat) if categorie is not None else True


class LeveringPreviewMixin:
    """GET-previews voor Sla over en Stoppen op een eigen schedule."""

    @action(
        detail=True,
        methods=["get"],
        url_path="skip-preview",
        permission_classes=[IsAuthenticated, OwnsScheduleOrTenantStaff],
    )  # type: ignore[untyped-decorator]
    def skip_preview(self, request: Request, pk: int | None = None) -> Response:
        """Wat Sla over nu zou doen: E1 klaarstaand, E2 vast, E3 geplande run."""
        schedule = self.get_object()  # type: ignore[attr-defined]
        data = skip_preview(schedule, incl_vat=_incl_vat(schedule))
        return Response(SkipPreviewSerializer(data).data)

    @action(
        detail=True,
        methods=["get"],
        url_path="stop-preview",
        permission_classes=[IsAuthenticated, OwnsScheduleOrTenantStaff],
    )  # type: ignore[untyped-decorator]
    def stop_preview(self, request: Request, pk: int | None = None) -> Response:
        """Wat Stoppen doet: welke klaarstaande bestelling vervalt en welke nog doorgaat."""
        schedule = self.get_object()  # type: ignore[attr-defined]
        data = stop_preview(schedule, incl_vat=_incl_vat(schedule))
        return Response(StopPreviewSerializer(data).data)
