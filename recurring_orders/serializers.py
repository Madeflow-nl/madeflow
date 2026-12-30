"""Serializers voor recurring_orders DRF endpoints.

Volgt CLAUDE.md security conventies en ADR-0002:
- Alle JSON input via Serializer, geen request.data.get() in views.
- validated_data is single source of truth voor wat de view ziet.
- Business rules in 2 lagen: validate(attrs) hier plus service als vangnet.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.utils.translation import gettext
from rest_framework import serializers

from accounts.utils import get_customer_account
from orders.models import Order
from recurring_orders.models import (
    FREQUENCY_CHOICES,
    FREQUENCY_CUSTOM_INTERVAL,
    FREQUENCY_SPECIFIC_WEEKDAYS,
    OrderSchedule,
)
from recurring_orders.permissions import is_medewerker
from recurring_orders.services.create import START_DATE_AFTER_TEMPLATE_MESSAGE


class OrderScheduleSerializer(serializers.ModelSerializer[OrderSchedule]):  # type: ignore[misc]
    """CRUD-serializer voor OrderSchedule.

    Cross-field validatie (frequency/config consistency, allows_on_account) staat
    hier EN in `services.create_schedule` voor callers die de Serializer overslaan.
    """

    frequency = serializers.ChoiceField(
        choices=FREQUENCY_CHOICES,
        error_messages={
            "invalid_choice": "Onbekende frequency.",
            "required": "frequency is verplicht.",
        },
    )

    # Eenmalige extra's (PLAN_EENMALIG_TOEVOEGEN): de kaart leest ze uit dezelfde
    # serializer als de afspraak zelf, zodat er geen extra query per kaart bij komt.
    extra_lines = serializers.SerializerMethodField()
    extra_amount = serializers.SerializerMethodField()
    extra_gaat_mee_met = serializers.SerializerMethodField()
    # De echte volgende levering (slaat overgeslagen dagen over); `next_run_date` kan op
    # een overgeslagen dag staan sinds Sla over hem als uitzondering onthoudt.
    volgende_levering = serializers.DateField(read_only=True)

    class Meta:
        model = OrderSchedule
        fields = [
            "id",
            "tenant",
            "customer",
            "template_order",
            "frequency",
            "weekday_mask",
            "interval_days",
            "start_date",
            "next_run_date",
            "volgende_levering",
            "last_generated_at",
            "is_active",
            "paused_until",
            "created_by_tenant",
            "created_at",
            "updated_at",
            "extra_lines",
            "extra_amount",
            "extra_gaat_mee_met",
        ]
        read_only_fields = [
            "id",
            "tenant",
            "next_run_date",
            "volgende_levering",
            "last_generated_at",
            "is_active",
            "paused_until",
            "created_by_tenant",
            "created_at",
            "updated_at",
            "extra_lines",
            "extra_amount",
            "extra_gaat_mee_met",
        ]

    def _open_extras(self, obj: OrderSchedule) -> list[Any]:
        """Open extra's van deze afspraak, uit de prefetch als die er is."""
        return [extra for extra in obj.extra_lines.all() if extra.consumed_at is None]

    def _prijscontext(self, obj: OrderSchedule) -> Any:
        """Prijsbepalende klantgegevens, één keer per klant in deze lijst."""
        from recurring_orders.services.mandate_overview import prijscontext_voor

        cache: dict[int, Any] = self.__dict__.setdefault("_prijscontext_cache", {})
        if obj.customer_id not in cache:
            cache[obj.customer_id] = prijscontext_voor(obj.customer)
        return cache[obj.customer_id]

    def get_extra_lines(self, obj: OrderSchedule) -> list[dict[str, Any]]:
        """Wat er eenmalig klaarstaat voor de eerstvolgende afhaal."""
        from recurring_orders.serializers_extra import ExtraLineReadSerializer

        data: list[dict[str, Any]] = ExtraLineReadSerializer(
            self._open_extras(obj),
            many=True,
            context={
                **self.context,
                "prijscontext": self._prijscontext(obj),
                "gaat_mee_met": self._gaat_mee_met(obj),
            },
        ).data
        return data

    def get_extra_amount(self, obj: OrderSchedule) -> str:
        """Som van de eenmalige regels, als "3.20"; regels zonder prijs tellen niet mee."""
        from recurring_orders.services.mandate_overview import amount_for_line

        context = self._prijscontext(obj)
        total = Decimal("0.00")
        for extra in self._open_extras(obj):
            amount = amount_for_line(extra, obj.customer, context=context)
            if amount is not None:
                total += amount
        return f"{total:.2f}"

    def _gaat_mee_met(self, obj: OrderSchedule) -> date:
        """Eén keer per kaart: de afhaal waar een open extra aan hangt."""
        from recurring_orders.services.extra_lines import extra_gaat_mee_met

        cache: dict[int, date] = self.__dict__.setdefault("_gaat_mee_met_cache", {})
        if obj.pk not in cache:
            self._zet_overgeslagen_voor_lijst(obj)
            cache[obj.pk] = extra_gaat_mee_met(obj)
        return cache[obj.pk]

    def _zet_overgeslagen_voor_lijst(self, obj: OrderSchedule) -> None:
        """In een lijst: de overgeslagen dagen van alle kaarten in één query (COMMIT_18)."""
        from recurring_orders.services.overgeslagen import zet_overgeslagen

        parent = getattr(self, "parent", None)
        lijst = getattr(parent, "instance", None) if parent is not None else None
        # `obj` kan een ander object zijn dan dat in de lijst (zelfde pk): allebei vullen.
        objecten = [*(list(lijst) if lijst is not None else []), obj]
        # De tenant van de request: `obj.tenant` zou een losse query per lijst kosten.
        request = self.context.get("request")
        tenant = getattr(request, "tenant", None) or obj.tenant
        zet_overgeslagen(objecten, tenant)

    def get_extra_gaat_mee_met(self, obj: OrderSchedule) -> str:
        """Afhaaldatum waar een nieuwe extra aan hangt (ISO)."""
        return self._gaat_mee_met(obj).isoformat()

    def validate_weekday_mask(self, value: list[int]) -> list[int]:
        if not isinstance(value, list):
            raise serializers.ValidationError("weekday_mask moet een lijst zijn.")
        if any(not isinstance(d, int) or d < 0 or d > 6 for d in value):
            raise serializers.ValidationError(
                "weekday_mask waarden moeten integers tussen 0 (maandag) en 6 (zondag) zijn."
            )
        if len(set(value)) != len(value):
            raise serializers.ValidationError("weekday_mask mag geen dubbele waarden bevatten.")
        return value

    def validate_interval_days(self, value: int | None) -> int | None:
        if value is None:
            return None
        if value < 1 or value > 365:
            raise serializers.ValidationError("interval_days moet tussen 1 en 365 liggen.")
        return value

    def validate_start_date(self, value: date) -> date:
        from django.utils import timezone

        if value < timezone.localdate():
            raise serializers.ValidationError("start_date mag niet in het verleden liggen.")
        return value

    def validate_template_order(self, value: Order) -> Order:
        request = self.context.get("request")
        if request is None:
            raise serializers.ValidationError("Geen request-context beschikbaar.")
        tenant = getattr(request, "tenant", None)
        if tenant is None or value.tenant_id != tenant.id:
            raise serializers.ValidationError("template_order behoort tot een andere bakkerij.")
        return value

    def _valideer_aanmaker(self, request: Any, customer: Any, attrs: dict[str, Any]) -> None:
        """Mag deze gebruiker deze herhaling aanmaken?

        Waarheids-contract: personeel mag alles binnen de eigen tenant. Een klant
        mag alleen zijn eigen herhaling, en alleen als hij op rekening koopt, de
        bronbestelling hem echt niets kost (100% korting, afhalen, bedrag nul) OF
        automatische incasso kiest. De incassoweg draagt
        zijn eigen beveiliging: er ontstaat pas een machtiging als de eerste
        bestelling via iDEAL betaald is, en `allows_on_account` gaat pas daarna aan
        (`ensure_customer_account_for_mandate`). Vooraf eisen zou die volgorde
        omdraaien en betekenen dat niemand zichzelf ooit kan machtigen.

        Kost de bronbestelling hem niets (`nulpad_voor_bestelling`), dan mag hij geen
        betaalwijze kiezen behalve op rekening: incasso kan hij nooit bevestigen
        (nul euro) en een betaalwijze per keer gaf elke week een onbetaalbare
        bestelling van nul. Leeg laten mag; `create_schedule` zet de afspraak dan op
        rekening. Kost hij wel iets, dan gelden de gewone wegen, ook bij 100% korting.

        Raises ValidationError; geeft niets terug.
        """
        from recurring_orders.services.mandate import PAYMENT_METHOD_DIRECT_DEBIT
        from recurring_orders.services.self_start import (
            REASON_NIETS_TE_BETALEN,
            nulpad_voor_bestelling,
        )

        if is_medewerker(request):
            return

        account = get_customer_account(request)
        gekozen = attrs.get("payment_method")
        nulpad = nulpad_voor_bestelling(account, attrs.get("template_order"))
        if nulpad and gekozen not in (None, "", "on_account"):
            raise serializers.ValidationError({"payment_method": gettext(REASON_NIETS_TE_BETALEN)})
        kiest_incasso = gekozen == PAYMENT_METHOD_DIRECT_DEBIT
        zonder_incasso = account is not None and (account.allows_on_account or nulpad)
        if account is None or (not zonder_incasso and not kiest_incasso):
            raise serializers.ValidationError(
                {
                    "non_field_errors": (
                        "Rekeningbestel-account vereist voor klant-initiated herhaling."
                    )
                }
            )
        if customer is not None and account.customer_id != customer.id:
            raise serializers.ValidationError(
                {"customer": "Klant mag alleen eigen schedules aanmaken."}
            )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Cross-field business rules (ADR-0002 regel 2)."""
        frequency = attrs.get("frequency") or (self.instance.frequency if self.instance else None)
        weekday_mask = attrs.get(
            "weekday_mask", self.instance.weekday_mask if self.instance else []
        )
        interval_days = attrs.get(
            "interval_days", self.instance.interval_days if self.instance else None
        )
        template_order = attrs.get(
            "template_order", self.instance.template_order if self.instance else None
        )
        start_date = attrs.get("start_date", self.instance.start_date if self.instance else None)

        # `fulfilment_date` en niet `pickup_date`: een bezorgbestelling heeft
        # geen afhaaldatum, dus de oude vergelijking liet elke startdatum door.
        bron_datum = template_order.fulfilment_date if template_order is not None else None
        if bron_datum is not None and start_date is not None and start_date <= bron_datum:
            raise serializers.ValidationError({"start_date": START_DATE_AFTER_TEMPLATE_MESSAGE})

        if frequency == FREQUENCY_SPECIFIC_WEEKDAYS and not weekday_mask:
            raise serializers.ValidationError(
                {
                    "weekday_mask": "Bij specific_weekdays moet weekday_mask minimaal een weekdag bevatten."
                }
            )
        if frequency == FREQUENCY_CUSTOM_INTERVAL and interval_days is None:
            raise serializers.ValidationError(
                {"interval_days": "Bij custom_interval moet interval_days gezet zijn."}
            )

        # Customer-template-order check: alleen relevant bij create (instance is None)
        request = self.context.get("request")
        if self.instance is None and request is not None:
            customer = attrs.get("customer")
            template_order = attrs.get("template_order")
            if customer is not None and template_order is not None:
                if template_order.customer_id != customer.id:
                    raise serializers.ValidationError(
                        {"template_order": "template_order behoort tot een andere klant."}
                    )
                tenant = getattr(request, "tenant", None)
                if (
                    tenant is not None
                    and OrderSchedule.objects.filter(
                        tenant=tenant,
                        customer=customer,
                        template_order=template_order,
                        is_active=True,
                    ).exists()
                ):
                    raise serializers.ValidationError(
                        {
                            "template_order": gettext(
                                "Er bestaat al een herhaling voor deze bestelling. "
                                "Stop de bestaande herhaling eerst via 'Mijn herhalingen'."
                            )
                        }
                    )

            self._valideer_aanmaker(request, customer, attrs)

        return attrs

    def create(self, validated_data: dict[str, Any]) -> OrderSchedule:
        """Delegeer naar service zodat business rules fail-closed worden geforceerd."""
        from recurring_orders.services import ScheduleValidationError, create_schedule

        request = self.context["request"]
        tenant = request.tenant
        is_staff = is_medewerker(request)

        try:
            return create_schedule(
                tenant=tenant,
                customer=validated_data["customer"],
                template_order=validated_data["template_order"],
                frequency=validated_data["frequency"],
                weekday_mask=validated_data.get("weekday_mask", []),
                interval_days=validated_data.get("interval_days"),
                start_date=validated_data["start_date"],
                created_by_tenant=is_staff,
                actor_user=request.user,
                language=self._start_language(),
            )
        except ScheduleValidationError as exc:
            raise serializers.ValidationError({"non_field_errors": [gettext(str(exc))]}) from exc

    def _start_language(self) -> str:
        """Taal van een klant die zelf start: de servergeresolvede schermtaal (COMMIT_56).

        Leeg voor een medewerker, zodat de klantvoorkeur geldt en nooit de taal van de
        medewerker. Nooit een veld uit de body.
        """
        request = self.context["request"]
        if is_medewerker(request):
            return ""
        return str(getattr(request, "LANGUAGE_CODE", "") or "")

    def update(self, instance: OrderSchedule, validated_data: dict[str, Any]) -> OrderSchedule:
        from recurring_orders.services import update_schedule

        updatable = {
            k: v
            for k, v in validated_data.items()
            if k in {"frequency", "weekday_mask", "interval_days", "start_date"}
        }
        return update_schedule(instance, **updatable)


class OrderSchedulePauseSerializer(serializers.Serializer):  # type: ignore[misc]
    """Input voor de pause-action: until_date in de toekomst.

    Optioneel `vervalt`: de bestelnummers die de pauze-bevestiging als "vervalt"
    liet zien. Wijkt dat af van wat pauzeren nu zou doen, dan 409 (koude blik 2).
    """

    vervalt = serializers.ListField(
        child=serializers.CharField(max_length=40, allow_blank=True), required=False, max_length=50
    )

    until_date = serializers.DateField(
        error_messages={
            "required": "until_date is verplicht.",
            "invalid": "until_date moet een geldige datum zijn (YYYY-MM-DD).",
        }
    )

    def validate_until_date(self, value: date) -> date:
        from django.utils import timezone

        if value <= timezone.localdate():
            raise serializers.ValidationError("until_date moet in de toekomst liggen.")
        return value


class ScheduleTemplateLineInputSerializer(serializers.Serializer):  # type: ignore[misc]
    """Eén regel binnen `ScheduleWijzigSerializer.lines` (serializers_wijzig.py).

    EXPLICIET zonder `unit_price`: prijs is server-side (resolve_price) en mag
    nooit uit user-input komen (fail-closed tegen DevTools-tweak).
    """

    # De bestaande vaste regel waar dit over gaat (koude blik 3 okt, bevinding 1);
    # weggelaten = nieuwe regel zodra een andere regel wel een id draagt.
    line_id = serializers.IntegerField(required=False, min_value=1)
    product_id = serializers.IntegerField(
        min_value=1,
        error_messages={
            "required": "product_id is verplicht.",
            "invalid": "product_id moet een geheel getal zijn.",
        },
    )
    quantity = serializers.IntegerField(
        min_value=1,
        max_value=999,
        error_messages={
            "required": "quantity is verplicht.",
            "invalid": "quantity moet een geheel getal zijn.",
            "min_value": "quantity moet minimaal 1 zijn.",
            "max_value": "quantity mag maximaal 999 zijn.",
        },
    )
    # Weggelaten = de opties en tekst van de bestaande regel blijven staan. Of de
    # opties bij het product horen, toetst de service (fail-closed, 400 in de view).
    selected_option_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
        max_length=20,
        error_messages={"not_a_list": "selected_option_ids moet een lijst zijn."},
    )
    custom_text = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=500, trim_whitespace=True
    )


class FrequencyUpdateSerializer(serializers.Serializer):  # type: ignore[misc]
    """Input voor `OrderScheduleViewSet.update_frequency` (COMMIT_22).

    Cross-field-validatie:
    - `specific_weekdays` vereist minimaal 1 weekdag in `weekday_mask`
    - `custom_interval` vereist `interval_days` in [1, 365]

    Voor andere frequencies worden mask/interval genegeerd (service-laag forceert
    ze terug naar []/None om stale waarden te vermijden).
    """

    frequency = serializers.ChoiceField(
        choices=FREQUENCY_CHOICES,
        error_messages={
            "invalid_choice": "Onbekende frequency.",
            "required": "frequency is verplicht.",
        },
    )
    weekday_mask = serializers.ListField(
        child=serializers.IntegerField(min_value=0, max_value=6),
        required=False,
        default=list,
    )
    interval_days = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=1,
        max_value=365,
        default=None,
    )

    def validate_weekday_mask(self, value: list[int]) -> list[int]:
        if len(set(value)) != len(value):
            raise serializers.ValidationError("weekday_mask mag geen dubbele waarden bevatten.")
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        frequency = attrs.get("frequency")
        weekday_mask = attrs.get("weekday_mask") or []
        interval_days = attrs.get("interval_days")

        if frequency == FREQUENCY_SPECIFIC_WEEKDAYS and not weekday_mask:
            raise serializers.ValidationError(
                {"weekday_mask": "Kies minimaal 1 weekdag bij 'specifieke weekdagen'."}
            )
        if frequency == FREQUENCY_CUSTOM_INTERVAL and interval_days is None:
            raise serializers.ValidationError(
                {"interval_days": "interval_days is verplicht bij 'eigen interval'."}
            )
        return attrs
