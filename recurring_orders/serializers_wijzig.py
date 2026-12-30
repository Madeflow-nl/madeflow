"""Input voor POST /api/order-schedules/<id>/wijzig/ (PLAN_HERHALING_WIJZIGEN_BAKKER).

Eigen module zodat `serializers.py` niet meegroeit (ADR-0007). Alles optioneel:
weggelaten = dat onderdeel blijft zoals het is. Vorm en tenant aan de voordeur;
de regels van de vaste bestelling zelf toetst `wijzig_vaste_bestelling` fail-closed.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.utils import timezone
from django.utils.translation import gettext
from rest_framework import serializers

from orders.models import PickupLocation
from recurring_orders.serializers import (
    FrequencyUpdateSerializer,
    ScheduleTemplateLineInputSerializer,
)


class ScheduleWijzigSerializer(serializers.Serializer):  # type: ignore[misc]
    """Afhaalpunt, ritme, volgende keer en regels in één keer.

    `pickup_location_id` wordt het `PickupLocation`-object, alleen uit de bakkerij
    in `context["tenant"]`. `ritme` volgt `FrequencyUpdateSerializer`.
    """

    lines = serializers.ListField(
        child=ScheduleTemplateLineInputSerializer(),
        required=False,
        allow_empty=False,
        max_length=100,
        error_messages={
            "empty": "Een vaste bestelling heeft minimaal één product.",
            "not_a_list": "lines moet een lijst zijn.",
        },
    )
    pickup_location_id = serializers.IntegerField(required=False, min_value=1)
    ritme = FrequencyUpdateSerializer(required=False)
    pickup_date = serializers.DateField(
        required=False,
        error_messages={"invalid": "pickup_date moet een geldige datum zijn (YYYY-MM-DD)."},
    )
    # Het bestelnummer dat de melding boven Opslaan noemde, of leeg als hij zei dat
    # het pas de keer erna geldt. Weggelaten = geen controle (zie
    # `controleer_verwachte_bestelling`).
    klaarstaande_order = serializers.CharField(required=False, allow_blank=True, max_length=40)
    # Alleen voor een medewerker: wel of geen mail "Je vaste bestelling is aangepast".
    # Van een klant genegeerd: die krijgt altijd een mail (beslissing 2a).
    mail_klant = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        # Aan de voordeur, zoals de oude template-location-serializer: een bezorgafspraak
        # heeft geen afhaalpunt. Fail-closed vangnet: `update_template_location`.
        schedule = self.context.get("schedule")
        template = getattr(schedule, "template", None)
        if "pickup_location_id" in attrs and getattr(template, "fulfilment_type", "") == "delivery":
            raise serializers.ValidationError(
                {
                    "pickup_location_id": "Deze vaste bestelling wordt bezorgd, dus er is geen "
                    "afhaalpunt te kiezen. Het bezorgadres pas je aan op de klantkaart."
                }
            )
        return attrs

    def validate_pickup_location_id(self, value: int) -> PickupLocation:
        from recurring_orders.services.temporary_location import temporary_location_refusal

        tenant = self.context.get("tenant")
        locatie: PickupLocation | None = (
            PickupLocation.objects.for_tenant(tenant).filter(pk=value).first()
            if tenant is not None
            else None
        )
        if locatie is None:
            raise serializers.ValidationError("Dit afhaalpunt bestaat niet bij deze bakkerij.")
        weigering = temporary_location_refusal(locatie)
        if weigering is not None:
            raise serializers.ValidationError(weigering)
        return locatie

    def validate_pickup_date(self, value: date) -> date:
        if value <= timezone.localdate():
            raise serializers.ValidationError("pickup_date moet in de toekomst liggen.")
        return value


class LeveringWijzigSerializer(serializers.Serializer):  # type: ignore[misc]
    """Input voor POST /api/order-schedules/<id>/levering/ (PLAN_HERHAALBESTELLING_BEGRIJPELIJK).

    Eén levering anders, met de scope erbij (recurrence edit scope). `run_date` en
    `scope` zijn allebei verplicht: een levering wordt nooit stil "alle volgende".
    Vorm aan de voordeur; of de datum een levering is, of de bestelling nog kan en of
    het product past, toetst `levering_scope` fail-closed.
    """

    run_date = serializers.DateField(
        error_messages={
            "required": "Zeg om welke levering het gaat.",
            "invalid": "run_date moet een geldige datum zijn (YYYY-MM-DD).",
        }
    )
    scope = serializers.ChoiceField(
        choices=["alleen_deze", "deze_en_volgende"],
        error_messages={
            "required": "Kies of dit alleen voor deze levering geldt of ook voor de volgende.",
            "invalid_choice": "Onbekende keuze voor de levering.",
        },
    )
    actie = serializers.ChoiceField(
        choices=["regels", "overslaan", "gewoon", "datum"],
        default="regels",
        error_messages={"invalid_choice": "Onbekende actie voor de levering."},
    )
    lines = serializers.ListField(
        child=ScheduleTemplateLineInputSerializer(),
        required=False,
        allow_empty=False,
        max_length=100,
        error_messages={"empty": "Kies minstens één product."},
    )
    # Alleen bij actie "datum": de dag waarop deze ene levering nu komt.
    nieuwe_datum = serializers.DateField(
        required=False,
        error_messages={"invalid": "nieuwe_datum moet een geldige datum zijn (YYYY-MM-DD)."},
    )
    # Alleen bij actie "datum" met een losse bestelling op die dag (COMMIT_8): leeg = vraag
    # het de klant, true = erbij voegen, false = toch apart.
    samenvoegen = serializers.BooleanField(required=False, allow_null=True, default=None)
    # Alleen voor een medewerker bij "deze en volgende": wel of geen wijzigmail.
    mail_klant = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        actie, scope = attrs["actie"], attrs["scope"]
        nieuwe_datum = attrs.get("nieuwe_datum")
        if actie == "datum" and scope != "alleen_deze":
            raise serializers.ValidationError(
                {"actie": "Een andere dag geldt alleen voor deze levering."}
            )
        if actie == "datum" and (nieuwe_datum is None or nieuwe_datum <= timezone.localdate()):
            raise serializers.ValidationError({"nieuwe_datum": gettext("Kies een dag na vandaag.")})
        if actie == "datum" and nieuwe_datum == attrs["run_date"]:
            raise serializers.ValidationError(
                {"nieuwe_datum": gettext("Kies een andere dag dan de huidige.")}
            )
        if actie != "datum" and nieuwe_datum is not None:
            raise serializers.ValidationError(
                {"nieuwe_datum": "Een nieuwe dag hoort alleen bij actie datum."}
            )
        if actie != "datum" and attrs.get("samenvoegen") is not None:
            raise serializers.ValidationError(
                {"samenvoegen": "Samenvoegen hoort alleen bij actie datum."}
            )
        if actie == "regels" and not attrs.get("lines"):
            raise serializers.ValidationError({"lines": "Kies minstens één product."})
        if actie != "regels" and attrs.get("lines"):
            raise serializers.ValidationError(
                {"lines": "Bij overslaan of terugzetten horen geen producten."}
            )
        if scope == "deze_en_volgende" and actie != "regels":
            raise serializers.ValidationError(
                {"actie": "Overslaan of terugzetten geldt alleen voor deze levering."}
            )
        return attrs

    def validate_run_date(self, value: date) -> date:
        if value <= timezone.localdate():
            raise serializers.ValidationError("Kies een levering in de toekomst.")
        return value
