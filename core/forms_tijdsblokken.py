"""Forms voor de instellingen-tab Tijdsblokken voor afhaal.

COMMIT_4a dekt het tenant-niveau (globale toggle + default capaciteit). COMMIT_4b voegt
per-locatie config + blok-CRUD toe. Voor de tenant-velden is een aparte service overkill
(``form.save()`` volstaat); voor blok-CRUD wel een service als fail-closed vangnet
(``orders/services/slot_admin.py``, ADR-0002 R2). Zie feature-doc.
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from core.forms import TenantForm, TenantModelForm
from core.models import Tenant
from orders.models import PickupLocation, PickupSlot


class TenantTimeSlotsSettingsForm(TenantModelForm):
    """Tenant-brede instellingen voor tijdsblokken (kill switch + default capaciteit)."""

    class Meta:
        model = Tenant
        fields = ["time_slots_enabled", "default_slot_capacity"]
        labels = {
            "time_slots_enabled": "Tijdsblokken-functie",
            "default_slot_capacity": "Maximaal aantal orders per blok",
        }
        help_texts = {
            "default_slot_capacity": (
                "Standaardwaarde. Per locatie kun je dit straks overschrijven."
            ),
        }
        widgets = {
            "default_slot_capacity": forms.NumberInput(attrs={"min": 1, "class": "form-input"}),
        }


class PickupLocationTimeSlotsForm(TenantModelForm):
    """Per-locatie instellingen: toggle + capaciteit-override.

    De view slaat per action maar een veld op (``update_fields``) zodat een
    toggle-POST de capaciteit niet wist en omgekeerd.
    """

    class Meta:
        model = PickupLocation
        fields = ["time_slots_enabled", "slot_capacity_override"]
        labels = {
            "time_slots_enabled": "Tijdsblokken aan voor deze locatie",
            "slot_capacity_override": "Capaciteit per blok",
        }
        widgets = {
            "slot_capacity_override": forms.NumberInput(attrs={"min": 1, "class": "form-input"}),
        }


class GenerateSlotsForm(TenantForm):
    """Genereer-knop per locatie: bloklengte-keuze voor de hele week (COMMIT_3).

    Eén knop per locatie (geen per-dag-variant). ``overwrite`` vervangt bestaande
    blokken van de open dagen; de service (``generate_slots_for_week``) is het
    fail-closed vangnet voor de bloklengte.
    """

    block_minutes = forms.TypedChoiceField(
        choices=[(30, "30 min"), (60, "60 min"), (90, "90 min")],
        coerce=int,
        initial=60,
    )
    overwrite = forms.BooleanField(required=False)


class CopyDayForm(TenantForm):
    """Neem de blokken van een andere weekdag over (COMMIT_4).

    ``target_weekday`` staat als hidden field in de template; ``source_weekday`` is de
    dropdown-keuze. De service (``copy_slots_from_day``) is het fail-closed vangnet voor
    de ``source == target``-no-op en de overschrijf-semantiek.
    """

    source_weekday = forms.TypedChoiceField(choices=PickupSlot.WEEKDAY_CHOICES, coerce=int)
    target_weekday = forms.TypedChoiceField(choices=PickupSlot.WEEKDAY_CHOICES, coerce=int)
    overwrite = forms.BooleanField(required=False)


class PickupSlotForm(TenantForm):
    """Een enkel tijdsblok (weekday, start, eind, capaciteit-override).

    Cross-field validatie in ``clean()``: ``start_time < end_time`` en geen overlap met
    een bestaand blok voor (locatie, weekdag), zichzelf uitgesloten bij een edit.
    """

    weekday = forms.TypedChoiceField(choices=PickupSlot.WEEKDAY_CHOICES, coerce=int)
    start_time = forms.TimeField(
        error_messages={
            "required": gettext_lazy("Vul een starttijd in."),
            "invalid": gettext_lazy("Ongeldige starttijd."),
        }
    )
    end_time = forms.TimeField(
        error_messages={
            "required": gettext_lazy("Vul een eindtijd in."),
            "invalid": gettext_lazy("Ongeldige eindtijd."),
        }
    )
    capacity_override = forms.IntegerField(required=False, min_value=1)

    def __init__(
        self,
        *args: Any,
        location: PickupLocation | None = None,
        instance_pk: int | None = None,
        **kwargs: Any,
    ) -> None:
        self.location = location
        self.instance_pk = instance_pk
        super().__init__(*args, **kwargs)

    def clean(self) -> dict[str, Any]:
        cleaned: dict[str, Any] = super().clean() or {}
        start = cleaned.get("start_time")
        end = cleaned.get("end_time")
        weekday = cleaned.get("weekday")
        if start is not None and end is not None and start >= end:
            raise forms.ValidationError({"end_time": _("Eindtijd moet na de starttijd liggen.")})
        if (
            start is not None
            and end is not None
            and weekday is not None
            and self.location is not None
            and self.tenant is not None
        ):
            existing = PickupSlot.objects.for_tenant(self.tenant).filter(
                location=self.location, weekday=weekday
            )
            if self.instance_pk is not None:
                existing = existing.exclude(pk=self.instance_pk)
            for slot in existing:
                if start < slot.end_time and slot.start_time < end:
                    raise forms.ValidationError(
                        _("Dit blok overlapt met een bestaand blok (%(van)s-%(tot)s).")
                        % {"van": f"{slot.start_time:%H:%M}", "tot": f"{slot.end_time:%H:%M}"}
                    )
        return cleaned


class LocationRefForm(TenantForm):
    """Resolveert een ``location_id`` naar een locatie van de tenant (isolatie)."""

    location_id = forms.IntegerField()

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.location: PickupLocation | None = None
        super().__init__(*args, **kwargs)

    def clean_location_id(self) -> int:
        assert self.tenant is not None
        loc_id = self.cleaned_data["location_id"]
        self.location = PickupLocation.objects.for_tenant(self.tenant).filter(pk=loc_id).first()
        if self.location is None:
            raise forms.ValidationError(_("Locatie niet gevonden."))
        return int(loc_id)


class SlotRefForm(TenantForm):
    """Resolveert een ``slot_id`` naar een blok van de tenant (isolatie)."""

    slot_id = forms.IntegerField()

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.slot: PickupSlot | None = None
        super().__init__(*args, **kwargs)

    def clean_slot_id(self) -> int:
        assert self.tenant is not None
        slot_id = self.cleaned_data["slot_id"]
        self.slot = PickupSlot.objects.for_tenant(self.tenant).filter(pk=slot_id).first()
        if self.slot is None:
            raise forms.ValidationError(_("Tijdsblok niet gevonden."))
        return int(slot_id)
