"""DRF ViewSet voor OrderSchedule CRUD plus custom actions pause/resume/stop.

Permission-model:
- Anonymous: 401 via IsAuthenticated.
- Staff (actieve medewerker vanaf employee in request.tenant, of superuser): ziet alle
  tenant-schedules, mag create voor willekeurige klant zonder allows_on_account.
- Klant (CustomerAccount): ziet alleen eigen schedules, mag alleen create als
  CustomerAccount.allows_on_account=True (afgedwongen in Serializer.validate).

Cross-tenant: get_queryset() filtert op request.tenant, dus klanten en staff
van tenant A zien geen schedules van tenant B (404 ipv 403 zodat bestaan niet lekt).
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.contrib.auth.decorators import login_required
from django.db.models import Prefetch, Q, QuerySet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.dates import WEEKDAYS_ABBR
from django.utils.translation import gettext as _
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from accounts.utils import get_customer_account
from core.mixins import role_required
from core.models import TenantStaff
from core.models.audit_log import ActorType
from payments.services_direct_debit import mandate_display
from recurring_orders.models import OrderSchedule, ScheduleExtraLine
from recurring_orders.models.template import PAYMENT_METHOD_CHOICES
from recurring_orders.permissions import HerhalingToegang, OwnsScheduleOrTenantStaff, is_medewerker
from recurring_orders.schedule_helpers import first_run_after
from recurring_orders.serializers import (
    OrderSchedulePauseSerializer,
)
from recurring_orders.serializers_mandate import OrderScheduleWithPaymentMethodSerializer
from recurring_orders.services import pause_schedule, resume_schedule, stop_schedule
from recurring_orders.services.bakker_overzicht import bakker_overzicht
from recurring_orders.services.betaalwijze_afspraak import BAKKER_KEUZES
from recurring_orders.services.create import ScheduleValidationError, skip_next_run
from recurring_orders.services.schedule_state import (
    bakker_status_label,
    schedule_actions,
    schedule_state,
)
from recurring_orders.views_extra import ExtraLineActionsMixin
from recurring_orders.views_levering import LeveringPreviewMixin
from recurring_orders.views_mandate import MandateActionsMixin
from recurring_orders.views_wijzig import LeveringActionMixin, WijzigActionMixin


# Nette klant-boodschap wanneer de pauze-berekening de iteratie-cap raakt
# (first_run_after) of de service-validatie faalt: fail-closed als 400, geen 500.
def _pauze_te_lang_msg() -> str:
    return _("De pauze-periode is te lang voor deze herhaalfrequentie. Kies een kortere pauze.")


#: Datum met jaar in de pauzepreview per taal (61T012); NL blijft "zaterdag 13 juni 2026".
_JAAR_FORMAAT = {"en": "l j F Y", "de": "l, j. F Y", "fr": "l j F Y"}


class RecurringOverviewFilterForm(forms.Form):
    """Querystring-filter voor /herhalingen/ overzichtspagina."""

    status = forms.ChoiceField(
        choices=[("active", "Alleen actief"), ("all", "Inclusief gestopt")],
        required=False,
        initial="active",
    )


def _order_brief(order: Any | None) -> dict[str, str] | None:
    """Het minimum dat de pagina over een geraakte bestelling moet tonen.

    Ordernummer om hem te herkennen, afhaaldatum om te zeggen wanneer hij komt.
    None als er geen bestelling bij deze actie betrokken was.
    """
    if order is None:
        return None
    # `fulfilment_date`: bij een bezorgafspraak is `pickup_date` altijd None, en
    # dan viel de bevestiging terug op een kale melding zonder datum.
    datum = order.fulfilment_date
    return {
        "order_number": order.order_number or "",
        "pickup_date": datum.isoformat() if datum else "",
    }


def _payment_method_label(schedule: OrderSchedule) -> str:
    """De betaalwijze van de herhaling, in de woorden van de keuzelijst."""
    template = schedule.template
    if template is None or not template.payment_method:
        return ""
    return str(dict(PAYMENT_METHOD_CHOICES).get(template.payment_method, template.payment_method))


def _vervaldata_van_wachtende_aanvragen(
    tenant: Any, schedules: list[OrderSchedule]
) -> dict[int, Any]:
    """Wanneer de openstaande aanvraag per klant vervalt.

    Eén query voor de hele lijst in plaats van een lookup per rij. Dezelfde
    berekening als de opruimtaak (``mandate_expires_at``), zodat de lijst en de
    opruiming nooit iets anders zeggen.
    """
    from payments.models import DirectDebitMandate
    from recurring_orders.services.mandate_invite import mandate_expires_at

    klanten = {s.customer_id for s in schedules if s.awaiting_confirmation}
    if not klanten:
        return {}
    return {
        m.customer_id: mandate_expires_at(m)
        for m in DirectDebitMandate.objects.for_tenant(tenant).filter(
            customer_id__in=klanten, status=DirectDebitMandate.STATUS_PENDING
        )
    }


def _frequency_label(schedule: OrderSchedule) -> str:
    """Het ritme in de woorden van de keuzelijst, aangevuld met wat het getal of de dagen zijn."""
    if schedule.frequency == "custom_interval":
        return _("Elke %(aantal)s dagen") % {"aantal": schedule.interval_days}
    label = str(schedule.get_frequency_display())
    if schedule.frequency == "specific_weekdays" and schedule.weekday_mask:
        dagen = ", ".join(str(WEEKDAYS_ABBR[d]) for d in schedule.weekday_mask if 0 <= d <= 6)
        return f"{label} ({dagen})" if dagen else label
    return label


def _schedule_queryset(tenant: Any) -> QuerySet[OrderSchedule]:
    """Alles wat het overzicht en het detailpaneel nodig hebben, in één ronde.

    Eén bron voor beide views: het paneel toont dezelfde gegevens als de rij,
    dus dezelfde joins en prefetches, en nooit een N+1 die alleen in het
    paneel opduikt.
    """
    qs: QuerySet[OrderSchedule] = (
        OrderSchedule.objects.for_tenant(tenant)
        .select_related(
            "customer",
            "template",
            "template__pickup_location",
            # Voor het adresblok in het paneel: bij een lege snapshot komt het
            # adres van de klantkaart, en zonder deze regel is dat een extra
            # query bovenop de adres-lookup zelf.
            "template__customer",
            "template_order",
        )
        .prefetch_related(
            # Eenmalige extra's die nog open staan: de bakker moet ze zien vóór
            # de run, anders staat er straks brood op de bon dat hij niet plande.
            Prefetch(
                "extra_lines",
                queryset=ScheduleExtraLine.objects.for_tenant(tenant)
                .filter(consumed_at__isnull=True)
                .select_related("product")
                .order_by("id"),
                to_attr="open_extras",
            ),
        )
    )
    return qs


def _schedule_row(
    schedule: OrderSchedule, vervalt_op: Any, *, met_adres: bool = False
) -> dict[str, Any]:
    """De afgeleide waarden bij één afspraak, voor de rij én het paneel.

    `bezorgregels` is leeg bij een afhaalafspraak; de template kiest daarop of
    hij een afhaalpunt of een adresblok toont. Zo staat de vraag "welke vorm is
    dit" één keer in Python en niet drie keer in een template.

    `met_adres` staat standaard uit, en dat is een querybudget-keuze. Het adres
    kost bij een lege snapshot een lookup op de klantkaart, en dat zou in de
    lijst een query per rij zijn voor iets wat de lijst niet eens toont. Alleen
    het paneel, dat één afspraak laat zien, vraagt erom.
    """
    from orders.services.shipping_address import shipping_address_lines_for_template

    mandate = mandate_display(schedule.customer)
    toestand = schedule_state(schedule)
    template = schedule.template
    is_bezorging = template is not None and template.fulfilment_type == "delivery"
    return {
        "schedule": schedule,
        "is_bezorging": is_bezorging,
        "bezorgregels": (
            shipping_address_lines_for_template(template)
            if met_adres and is_bezorging and template is not None
            else []
        ),
        "frequency_label": _frequency_label(schedule),
        "payment_label": _payment_method_label(schedule),
        "payment_code": schedule.template.payment_method if schedule.template else "",
        "mandate": mandate,
        "state": toestand,
        "status_label": bakker_status_label(toestand),
        "vervalt_op": vervalt_op if schedule.awaiting_confirmation else None,
        "open_extras": list(getattr(schedule, "open_extras", [])),
        "actions": schedule_actions(
            schedule, mandate_pending=mandate is not None and mandate.status == "pending"
        ),
    }


def _telling(actief: int, wachtend: int, totaal: int, met_gestopt: bool) -> str:
    """De telling in de subtitel als één zin, zodat de template geen losse spaties lijmt."""
    waarden = {"actief": actief, "wachtend": wachtend, "totaal": totaal}
    if wachtend and met_gestopt:
        return (
            _(
                "%(actief)s actief, %(wachtend)s wacht op bevestiging "
                "(%(totaal)s totaal, inclusief gestopt)"
            )
            % waarden
        )
    if wachtend:
        return _("%(actief)s actief, %(wachtend)s wacht op bevestiging") % waarden
    if met_gestopt:
        return _("%(actief)s actief (%(totaal)s totaal, inclusief gestopt)") % waarden
    return _("%(actief)s actief") % waarden


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def recurring_overview(request: HttpRequest) -> HttpResponse:
    """Backoffice overzichtspagina: alle herhaal-afspraken in deze tenant.

    Toont per schedule: klant, frequentie, volgende pickup-datum, betaling,
    status, acties. Filter via querystring ?status=active (default) / ?status=all.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    form = RecurringOverviewFilterForm(request.GET or None)
    if form.is_valid() and form.cleaned_data.get("status") == "all":
        show_inactive = True
    else:
        show_inactive = False

    qs = _schedule_queryset(tenant).order_by("next_run_date")
    if not show_inactive:
        # Loopt of wacht. Een wachtende aanvraag hoort niet achter een filter:
        # daar moet de bakker juist iets mee (opnieuw sturen zolang het nog kan).
        # Gestopt blijft wel achter "Inclusief gestopt": dat is verleden tijd.
        qs = qs.filter(Q(is_active=True) | Q(awaiting_confirmation=True))

    advance_days = getattr(tenant, "recurring_order_advance_days", 7) or 7
    schedules = list(qs)
    # Overgeslagen leveringen in één query, zodat "volgende" nooit een overgeslagen dag is.
    from recurring_orders.services.overgeslagen import zet_overgeslagen

    zet_overgeslagen(schedules, tenant)
    vervaldata = _vervaldata_van_wachtende_aanvragen(tenant, schedules)
    rows = [_schedule_row(s, vervaldata.get(s.customer_id)) for s in schedules]
    active_count = sum(1 for s in schedules if s.is_active)
    wachtend_count = sum(1 for s in schedules if s.awaiting_confirmation)

    context = {
        "rows": rows,
        "show_inactive": show_inactive,
        "active_count": active_count,
        "wachtend_count": wachtend_count,
        "total_count": len(schedules),
        "telling": _telling(active_count, wachtend_count, len(schedules), show_inactive),
        "advance_days": advance_days,
        "today": timezone.localdate(),
        # Keuzerondjes in het paneel Betaalwijze; één bron met de serializer.
        "payment_method_choices": BAKKER_KEUZES,
    }
    return render(request, "recurring_orders/overview.html", context)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def schedule_quickview(request: HttpRequest, pk: int) -> HttpResponse:
    """Het detailpaneel van één vaste afspraak, als HTML-fragment.

    Zelfde gegevens en zelfde helpers als de rij in het overzicht, zodat het
    paneel nooit iets anders zegt dan de lijst. Een afspraak van een andere
    bakkerij bestaat hier niet: ``for_tenant`` maakt er een 404 van.
    """
    # audit: geen gebruikersactie - een paneel openen is lezen, net als de order-quickview
    tenant = request.tenant  # type: ignore[attr-defined]
    schedule = get_object_or_404(_schedule_queryset(tenant), pk=pk)
    vervaldata = _vervaldata_van_wachtende_aanvragen(tenant, [schedule])
    context = {
        "row": _schedule_row(schedule, vervaldata.get(schedule.customer_id), met_adres=True),
        "schedule": schedule,
        "overzicht": bakker_overzicht(schedule),
    }
    return render(request, "recurring_orders/partials/_quickview.html", context)


class OrderScheduleViewSet(
    ExtraLineActionsMixin,
    LeveringPreviewMixin,
    MandateActionsMixin,
    WijzigActionMixin,
    LeveringActionMixin,
    ModelViewSet,  # type: ignore[misc]
):
    """CRUD + pause/resume/stop voor OrderSchedule."""

    # Betaalwijze-variant: dezelfde CRUD plus het veld `payment_method`, zodat
    # de bakker een herhaling met automatische incasso kan aanmaken
    # (recurring_orders/serializers_mandate.py).
    serializer_class = OrderScheduleWithPaymentMethodSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self) -> list[BasePermission]:
        # Ook actions met eigen permission_classes moeten dezelfde rolgrens toetsen.
        return [*super().get_permissions(), HerhalingToegang()]

    def get_queryset(self) -> QuerySet[OrderSchedule]:
        tenant = getattr(self.request, "tenant", None)
        if tenant is None:
            return OrderSchedule.objects.none()

        qs: QuerySet[OrderSchedule] = (
            OrderSchedule.objects.for_tenant(tenant).select_related("customer", "template_order")
            # Eenmalige extra's komen in dezelfde ronde mee, geen query per kaart.
            .prefetch_related("extra_lines__product__vat_category")
        )

        if self._is_staff(self.request):
            return qs

        # Klant-rol: alleen eigen schedules
        account = get_customer_account(self.request)
        if account is None:
            return qs.none()
        return qs.filter(customer=account.customer)

    @staticmethod
    def _is_staff(request: Request) -> bool:
        return is_medewerker(request)

    @action(detail=True, methods=["post"])  # type: ignore[untyped-decorator]
    def pause(self, request: Request, pk: int | None = None) -> Response:
        schedule = self.get_object()
        input_serializer = OrderSchedulePauseSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        from recurring_orders.services.levering import LeveringVeranderdError

        actor_type = ActorType.STAFF if self._is_staff(request) else ActorType.CUSTOMER
        try:
            pause_schedule(
                schedule,
                until_date=input_serializer.validated_data["until_date"],
                actor_user=request.user,
                actor_type=actor_type,
                skip_kind="window_pause",
                verwacht_vervalt=input_serializer.validated_data.get("vervalt"),
            )
        except LeveringVeranderdError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except (ScheduleValidationError, ValueError):
            return Response(
                {"until_date": [_pauze_te_lang_msg()]}, status=status.HTTP_400_BAD_REQUEST
            )
        return Response(self.get_serializer(schedule).data)

    @action(
        detail=True,
        methods=["get"],
        url_path="pause-preview",
        permission_classes=[IsAuthenticated, OwnsScheduleOrTenantStaff],
    )  # type: ignore[untyped-decorator]
    def pause_preview(self, request: Request, pk: int | None = None) -> Response:
        """Read-only preview: eerste afhaal ná een gekozen pauze-tot-datum.

        Geen mutatie; laat de UI de uitkomst tonen vóór bevestigen. Rekent via
        dezelfde `first_run_after`-engine als de echte pauze (single-source).
        """
        from django.utils.formats import date_format
        from django.utils.translation import get_language
        from django.utils.translation import override as translation_override

        schedule = self.get_object()
        input_serializer = OrderSchedulePauseSerializer(data=request.query_params)
        input_serializer.is_valid(raise_exception=True)
        try:
            resume_date = first_run_after(
                frequency=schedule.frequency,
                weekday_mask=schedule.weekday_mask,
                interval_days=schedule.interval_days,
                from_date=schedule.next_run_date,
                until_date=input_serializer.validated_data["until_date"],
            )
        except ValueError:
            return Response(
                {"until_date": [_pauze_te_lang_msg()]}, status=status.HTTP_400_BAD_REQUEST
            )
        from recurring_orders.serializers_levering import PauzePreviewSerializer
        from recurring_orders.services.levering_preview import dag_datum_taal, pauze_preview
        from recurring_orders.views_levering import _incl_vat

        # Datums in de taal van de klant (61T012); NL ongewijzigd.
        formaat = _JAAR_FORMAAT.get((get_language() or "nl")[:2])
        if formaat:
            display = date_format(resume_date, formaat)
        else:
            with translation_override("nl"):
                display = date_format(resume_date, "l j F Y")
        until = input_serializer.validated_data["until_date"]
        preview = pauze_preview(schedule, until, incl_vat=_incl_vat(schedule))
        # "Daarna": de eerste levering die komt, ook een die al klaarstaat voor ná de pauze.
        eerstvolgende = preview.pop("eerstvolgende")
        daarna = min(resume_date, eerstvolgende) if eerstvolgende else resume_date
        data = {
            "resume_date": resume_date.isoformat(),
            "resume_date_display": display,
            # "Daarna" en de knop in de bevestiging, in de taal van de klant (61T011/12).
            "resume_tekst": dag_datum_taal(daarna),
            "tot_tekst": dag_datum_taal(until),
            **preview,
        }
        return Response(PauzePreviewSerializer(data).data)

    @action(
        detail=True,
        methods=["post"],
        url_path="skip-next-run",
        permission_classes=[IsAuthenticated, OwnsScheduleOrTenantStaff],
    )  # type: ignore[untyped-decorator]
    def skip_next_run(self, request: Request, pk: int | None = None) -> Response:
        """Sla de eerstvolgende levering over (beslissing 3, 29 sep 2026).

        Optioneel `datum`: wat de bevestiging liet zien. Wijkt dat af van wat de
        server nu zou doen, dan 409 en verandert er niets.
        """
        from recurring_orders.serializers_levering import SkipBevestigingSerializer
        from recurring_orders.services.levering import LeveringVeranderdError

        schedule = self.get_object()
        invoer = SkipBevestigingSerializer(data=request.data or {})
        invoer.is_valid(raise_exception=True)
        actor_type = ActorType.STAFF if self._is_staff(request) else ActorType.CUSTOMER
        try:
            skip_next_run(
                schedule,
                actor_user=request.user,
                actor_type=actor_type,
                verwacht_datum=invoer.validated_data.get("datum"),
            )
        except LeveringVeranderdError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        schedule.refresh_from_db()
        return Response(self.get_serializer(schedule).data)

    @action(detail=True, methods=["post"])  # type: ignore[untyped-decorator]
    def resume(self, request: Request, pk: int | None = None) -> Response:
        schedule = self.get_object()
        try:
            resume_schedule(
                schedule,
                actor_user=request.user,
                actor_type=ActorType.STAFF if self._is_staff(request) else ActorType.CUSTOMER,
            )
        except ScheduleValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(schedule).data)

    @action(detail=True, methods=["post"])  # type: ignore[untyped-decorator]
    def stop(self, request: Request, pk: int | None = None) -> Response:
        from recurring_orders.serializers_levering import StopBevestigingSerializer
        from recurring_orders.services.levering import LeveringVeranderdError

        schedule = self.get_object()
        invoer = StopBevestigingSerializer(data=request.data or {})
        invoer.is_valid(raise_exception=True)
        # Alleen de klantkaart toont vooraf welke klaarstaande bestelling vervalt.
        try:
            stop_schedule(
                schedule,
                actor_user=request.user,
                annuleer_klaarstaande=not self._is_staff(request),
                verwacht_vervalt=invoer.validated_data.get("vervalt"),
            )
        except LeveringVeranderdError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(self.get_serializer(schedule).data)
