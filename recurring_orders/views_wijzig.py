"""API-actie: een vaste bestelling in één keer wijzigen (PLAN_HERHALING_WIJZIGEN_BAKKER).

Eigen module zodat `views.py` niet meegroeit (ADR-0007). Alleen HTTP en binding:
`ScheduleWijzigSerializer` valideert de invoer, `wijzig_vaste_bestelling` doet het
werk in één transactie en weigert fail-closed. Rol: de klant op zijn eigen afspraak
of een medewerker vanaf employee (`EigenaarOfMedewerker`).
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from rest_framework import status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core.models.audit_log import ActorType
from orders.services.order_edit import OrderEditNotAllowed
from recurring_orders.permissions import EigenaarOfMedewerker, is_medewerker
from recurring_orders.serializers_wijzig import LeveringWijzigSerializer, ScheduleWijzigSerializer
from recurring_orders.services.extra_lines import ProductNietLeverbaarError
from recurring_orders.services.levering import LeveringVeranderdError
from recurring_orders.services.levering_datum import NieuweDagError
from recurring_orders.services.levering_samenvoegen import SamenvoegVraag
from recurring_orders.services.levering_scope import (
    GeenLeveringError,
    LeveringVastError,
    wijzig_alleen_deze,
    wijzig_deze_en_volgende,
)
from recurring_orders.services.template_edit import (
    CapacityExceededError,
    DateInPastError,
    DateNotBookableError,
    FrequencyLocationMismatchError,
    InactiveScheduleError,
    InvalidFrequencyConfigError,
    InvalidLocationForTenantError,
    InvalidProductForTemplateError,
    LocationClosedOnDateError,
    NoLocationOnDeliveryScheduleError,
    TemporaryLocationError,
    TenantClosedOnDateError,
)
from recurring_orders.services.vaste_bestelling_wijzig import (
    Ritme,
    Verandering,
    WijzigUitkomst,
    wijzig_vaste_bestelling,
)
from recurring_orders.views_levering import _klaarstaande_data

if TYPE_CHECKING:
    from rest_framework.request import Request

#: Weigering van de service -> het invoerveld waar hij over gaat (voor de melding in de modal).
_VELD_VAN_FOUT: dict[type[Exception], str] = {
    InvalidLocationForTenantError: "pickup_location_id",
    NoLocationOnDeliveryScheduleError: "pickup_location_id",
    TemporaryLocationError: "pickup_location_id",
    LocationClosedOnDateError: "pickup_location_id",
    FrequencyLocationMismatchError: "ritme",
    InvalidFrequencyConfigError: "ritme",
    DateInPastError: "pickup_date",
    DateNotBookableError: "pickup_date",
    TenantClosedOnDateError: "pickup_date",
    CapacityExceededError: "lines",
    InvalidProductForTemplateError: "lines",
}


class WijzigActionMixin:
    """POST wijzig/: afhaalpunt, ritme, volgende keer en regels in één keer."""

    @action(
        detail=True,
        methods=["post"],
        url_path="wijzig",
        permission_classes=[IsAuthenticated, EigenaarOfMedewerker],
    )  # type: ignore[untyped-decorator]
    def wijzig(self, request: Request, pk: int | None = None) -> Response:
        """Wijzig wat is meegestuurd; antwoord met de afspraak en wat er veranderde."""
        schedule = self.get_object()  # type: ignore[attr-defined]
        invoer = ScheduleWijzigSerializer(
            data=request.data,
            context={"tenant": getattr(request, "tenant", None), "schedule": schedule},
        )
        invoer.is_valid(raise_exception=True)
        data = invoer.validated_data
        ritme = data.get("ritme")
        medewerker = is_medewerker(request)
        try:
            uitkomst = wijzig_vaste_bestelling(
                schedule,
                regels=data.get("lines"),
                locatie=data.get("pickup_location_id"),
                ritme=(
                    Ritme(
                        ritme["frequency"],
                        list(ritme.get("weekday_mask") or []),
                        ritme.get("interval_days"),
                    )
                    if ritme is not None
                    else None
                ),
                datum=data.get("pickup_date"),
                verwacht_order=data.get("klaarstaande_order"),
                actor_user=request.user,
                actor_type=ActorType.STAFF if medewerker else ActorType.CUSTOMER,
                # Klant altijd een mail; de bakkerij kiest (mail-keuze in de modal).
                mail=not medewerker or data["mail_klant"],
                # De schermen sturen line_id voor elke bestaande regel; zonder id is nieuw.
                regels_op_id=True,
            )
        except (InactiveScheduleError, LeveringVeranderdError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except tuple(_VELD_VAN_FOUT) as exc:
            return Response(
                {"detail": str(exc), "veld": _VELD_VAN_FOUT[type(exc)]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        schedule.refresh_from_db()
        return Response(
            {
                **self.get_serializer(schedule).data,  # type: ignore[attr-defined]
                **_klaarstaande_data(uitkomst.klaarstaande),
                **_verhuizing(uitkomst),
                "veranderingen": [_als_json(v) for v in uitkomst.veranderingen],
            }
        )


class LeveringActionMixin:
    """POST levering/: één levering anders, alleen deze of deze en alle volgende."""

    @action(
        detail=True,
        methods=["post"],
        url_path="levering",
        permission_classes=[IsAuthenticated, EigenaarOfMedewerker],
    )  # type: ignore[untyped-decorator]
    def levering(self, request: Request, pk: int | None = None) -> Response:
        """Wijzig één levering met scope; antwoord met de afspraak en wat er gebeurde."""
        schedule = self.get_object()  # type: ignore[attr-defined]
        invoer = LeveringWijzigSerializer(data=request.data)
        invoer.is_valid(raise_exception=True)
        data = invoer.validated_data
        medewerker = is_medewerker(request)
        actor_type = ActorType.STAFF if medewerker else ActorType.CUSTOMER
        regels = [_regel_voor_service(r) for r in data.get("lines") or []]
        try:
            if data["scope"] == "alleen_deze":
                resultaat = _alleen_deze(
                    schedule, data, regels, user=request.user, actor_type=actor_type
                )
            else:
                volgende = wijzig_deze_en_volgende(
                    schedule,
                    data["run_date"],
                    regels=regels,
                    actor_user=request.user,
                    actor_type=actor_type,
                    mail=not medewerker or data["mail_klant"],
                )
                resultaat = {
                    "weekday": volgende.weekday,
                    "behouden": [d.isoformat() for d in volgende.behouden],
                    "meegegaan": [o.order_number or "" for o in volgende.meegegaan],
                    "blijft_staan": [o.order_number or "" for o in volgende.blijft_staan],
                }
        except InactiveScheduleError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except SamenvoegVraag as vraag:
            # Op de nieuwe dag staat een losse bestelling: de lade vraagt erbij of apart.
            return Response(_samenvoeg_vraag(vraag), status=status.HTTP_409_CONFLICT)
        except NieuweDagError as exc:
            # Iets aan de gekozen nieuwe dag (dicht, vol, bezet, besteltijd voorbij).
            return Response(
                {"detail": str(exc), "veld": "nieuwe_datum"}, status=status.HTTP_400_BAD_REQUEST
            )
        except (GeenLeveringError, LeveringVastError) as exc:
            return Response(
                {"detail": str(exc), "veld": "run_date"}, status=status.HTTP_400_BAD_REQUEST
            )
        except (ProductNietLeverbaarError, OrderEditNotAllowed) as exc:
            # Product op die dag niet te krijgen (eigen besteltijd, geen prijs) of de
            # klaarstaande bestelling laat het niet toe: nette 400, geen 500 (koude blik 6).
            return Response(
                {"detail": str(exc), "veld": "lines"}, status=status.HTTP_400_BAD_REQUEST
            )
        except tuple(_VELD_VAN_FOUT) as exc:
            return Response(
                {"detail": str(exc), "veld": _VELD_VAN_FOUT[type(exc)]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        schedule.refresh_from_db()
        return Response(
            {
                **self.get_serializer(schedule).data,  # type: ignore[attr-defined]
                "scope": data["scope"],
                "run_date": data["run_date"].isoformat(),
                **resultaat,
            }
        )


def _alleen_deze(
    schedule: Any, data: dict[str, Any], regels: list[dict[str, Any]], *, user: Any, actor_type: str
) -> dict[str, Any]:
    """Scope "alleen_deze": voer uit en geef wat de lade terug wil zien."""
    alleen = wijzig_alleen_deze(
        schedule,
        data["run_date"],
        actie=data["actie"],
        regels=regels or None,
        nieuwe_datum=data.get("nieuwe_datum"),
        samenvoegen=data.get("samenvoegen"),
        actor_user=user,
        actor_type=actor_type,
    )
    return {
        "soort": alleen.soort,
        "actie": alleen.actie,
        "order_number": alleen.order.order_number if alleen.order else "",
        "nieuwe_datum": alleen.nieuwe_datum.isoformat() if alleen.nieuwe_datum else None,
        "samengevoegd": alleen.samengevoegd,
    }


def _samenvoeg_vraag(vraag: SamenvoegVraag) -> dict[str, Any]:
    """Het 409-antwoord voor de lade; `uitleg` alleen als alleen apart kan."""
    return {
        "detail": str(vraag),
        "vraag": "samenvoegen",
        "kan_erbij": vraag.kan_erbij,
        "order_number": vraag.order.order_number or "",
        "datum": vraag.dag.isoformat(),
        "uitleg": "" if vraag.kan_erbij else vraag.uitleg(),
    }


def _regel_voor_service(regel: dict[str, Any]) -> dict[str, Any]:
    """Een regel uit de serializer in de vorm van `regels_snapshot` voor `levering_scope`."""
    uit: dict[str, Any] = {"product_id": regel["product_id"], "quantity": regel["quantity"]}
    if "selected_option_ids" in regel:
        uit["option_ids"] = list(regel["selected_option_ids"])
    if "custom_text" in regel:
        uit["custom_text"] = regel["custom_text"]
    return uit


def _verhuizing(uitkomst: WijzigUitkomst) -> dict[str, Any]:
    from recurring_orders.views import _order_brief

    return {
        "moved_order": _order_brief(uitkomst.verhuisd),
        "stuck_order": _order_brief(uitkomst.blijft_staan),
    }


def _als_json(verandering: Verandering) -> dict[str, Any]:
    return {
        "onderdeel": verandering.onderdeel,
        "oud": _waarde(verandering.oud),
        "nieuw": _waarde(verandering.nieuw),
    }


def _waarde(waarde: Any) -> Any:
    if isinstance(waarde, date):
        return waarde.isoformat()
    if isinstance(waarde, Ritme):
        return {
            "frequency": waarde.frequency,
            "weekday_mask": list(waarde.weekday_mask),
            "interval_days": waarde.interval_days,
        }
    return waarde
