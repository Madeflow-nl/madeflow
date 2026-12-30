"""Settings tab view voor Tijdsblokken voor afhaal.

Tenant-niveau (toggle + default capaciteit) plus per-locatie config en blok-CRUD.
POST routeert op een ``action``-token; alle user-input loopt via een Form, business
rules zijn dubbel afgedekt (Form + ``slot_admin``-service).

Auto-opslaan toggles: de hoofd-toggle en de locatie-toggle slaan zichzelf op via een
``change``-submit (geen knop). Het capaciteit-getal houdt zijn eigen knop. Zie
``docs/features/tijdsblokken-invul-ux.md``.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from django.contrib import messages
from django.http import HttpRequest
from django.utils import timezone
from django.utils.translation import gettext as _

from core.forms_tijdsblokken import (
    CopyDayForm,
    GenerateSlotsForm,
    LocationRefForm,
    PickupLocationTimeSlotsForm,
    PickupSlotForm,
    SlotRefForm,
    TenantTimeSlotsSettingsForm,
)
from core.views_settings_base import SettingsTabView
from orders.models import PickupLocation, PickupSlot
from orders.services import slot_admin
from orders.services.slot_capacity import get_effective_capacity
from orders.services.slot_occupancy import upcoming_occupancy
from orders.services.slot_warnings import config_warnings


class TijdsblokkenSettingsView(SettingsTabView):
    """Tab Tijdsblokken voor afhaal."""

    tab_slug = "tijdsblokken"

    # Sessie-key voor het eenmalige "Opgeslagen"-vinkje na een toggle-opslag. Gekoppeld
    # aan de redirect (gepopt in get_tab_context), niet aan de toggle-staat, zodat het
    # vinkje niet bij elke page-load opnieuw verschijnt.
    SAVED_SESSION_KEY = "tijdsblokken_saved"

    @staticmethod
    def _opening_for_weekday(location: PickupLocation, weekday: int) -> str:
        """Lees de openingstijden van een weekdag uit ``opening_schedule``."""
        day = (location.opening_schedule or {}).get(str(weekday), {})
        if day.get("open"):
            return f"{day.get('from', '')} - {day.get('until', '')}"
        return "gesloten"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]
        today = timezone.localdate()
        locations = list(PickupLocation.objects.for_tenant(tenant).order_by("name"))
        slots_by_loc_day: dict[int, dict[int, list[PickupSlot]]] = defaultdict(
            lambda: defaultdict(list)
        )
        for slot in PickupSlot.objects.for_tenant(tenant).order_by("weekday", "start_time"):
            slots_by_loc_day[slot.location_id][slot.weekday].append(slot)

        tenant_default = tenant.default_slot_capacity
        location_rows = []
        for location in locations:
            schedule = location.opening_schedule or {}
            loc_override = location.slot_capacity_override
            all_slots: list[PickupSlot] = []
            days = []
            for num, label in PickupSlot.WEEKDAY_CHOICES:
                day_slots = slots_by_loc_day[location.id][num]
                # Verrijk elk blok met de effectieve capaciteit (cascade) + herkomst,
                # zodat de template altijd de werkende waarde toont, niet alleen bij
                # een override. Geen extra query: de slots zitten al in geheugen.
                for slot in day_slots:
                    slot.effective_capacity = get_effective_capacity(  # type: ignore[attr-defined]
                        tenant_default, loc_override, slot.capacity_override
                    )
                    slot.is_capacity_override = slot.capacity_override is not None  # type: ignore[attr-defined]
                all_slots.extend(day_slots)
                days.append(
                    {
                        "num": num,
                        "label": _(label),
                        "opening": self._opening_for_weekday(location, num),
                        "is_open": bool(schedule.get(str(num), {}).get("open")),
                        "slots": day_slots,
                    }
                )
            location_rows.append(
                {
                    "location": location,
                    "days": days,
                    "occupancy": upcoming_occupancy(tenant, location, today),
                    "has_slots": bool(all_slots),
                    "can_generate": any(d.get("open") for d in schedule.values()),
                    "show_quickstart": (
                        location.time_slots_enabled
                        and not all_slots
                        and any(d.get("open") for d in schedule.values())
                    ),
                    "effective_capacity": get_effective_capacity(
                        tenant_default, loc_override, None
                    ),
                    "capacity_inherited": loc_override is None,
                    "warnings": config_warnings(location, schedule, all_slots),
                }
            )

        return {
            "slot_hold_minutes": 10,
            "location_rows": location_rows,
            "weekday_choices": [(num, _(label)) for num, label in PickupSlot.WEEKDAY_CHOICES],
            "saved_marker": request.session.pop(self.SAVED_SESSION_KEY, None),
        }

    @staticmethod
    def _add_form_errors(request: HttpRequest, form: Any) -> None:
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, str(err))

    def handle_post(self, request: HttpRequest) -> str | None:
        action = request.POST.get("action", "")
        handlers = {
            "save_tenant_toggle": self._handle_tenant_toggle,
            "save_tenant_capacity": self._handle_tenant_capacity,
            "toggle_location": self._handle_toggle_location,
            "update_location_capacity": self._handle_update_location_capacity,
            "generate_slots": self._handle_generate_slots,
            "quickstart": self._handle_quickstart,
            "copy_day": self._handle_copy_day,
            "create_slot": self._handle_create_slot,
            "update_slot": self._handle_update_slot,
            "delete_slot": self._handle_delete_slot,
        }
        handler = handlers.get(action)
        if handler is None:
            messages.error(request, _("Onbekende actie."))
            return "handled"
        return handler(request)

    def _handle_tenant_toggle(self, request: HttpRequest) -> str | None:
        """Sla alleen de hoofd-toggle op (auto-opslaan, geen knop).

        Het capaciteit-veld is in de form verplicht maar zit niet in dit mini-form;
        we injecteren server-side de huidige waarde zodat de validatie slaagt en
        persisteren daarna alleen ``time_slots_enabled`` via ``update_fields``.
        """
        tenant = request.tenant  # type: ignore[attr-defined]
        data = request.POST.copy()
        data["default_slot_capacity"] = tenant.default_slot_capacity
        form = TenantTimeSlotsSettingsForm(data, instance=tenant, tenant=tenant)
        if not form.is_valid():
            self._add_form_errors(request, form)
            return "handled"
        tenant.time_slots_enabled = form.cleaned_data["time_slots_enabled"]
        tenant.save(update_fields=["time_slots_enabled"])
        request.session[self.SAVED_SESSION_KEY] = "tenant"
        return "handled"

    def _handle_tenant_capacity(self, request: HttpRequest) -> str | None:
        """Sla alleen het capaciteit-getal op (houdt zijn eigen knop)."""
        tenant = request.tenant  # type: ignore[attr-defined]
        form = TenantTimeSlotsSettingsForm(request.POST, instance=tenant, tenant=tenant)
        if not form.is_valid():
            self._add_form_errors(request, form)
            return "handled"
        tenant.default_slot_capacity = form.cleaned_data["default_slot_capacity"]
        tenant.save(update_fields=["default_slot_capacity"])
        return None

    def _resolve_location(self, request: HttpRequest) -> PickupLocation | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        ref = LocationRefForm(request.POST, tenant=tenant)
        if not ref.is_valid():
            messages.error(request, _("Locatie niet gevonden."))
            return None
        return ref.location

    def _handle_toggle_location(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        location = self._resolve_location(request)
        if location is None:
            return "handled"
        form = PickupLocationTimeSlotsForm(request.POST, instance=location, tenant=tenant)
        if not form.is_valid():
            self._add_form_errors(request, form)
            return "handled"
        slot_admin.toggle_location_slots(location, form.cleaned_data["time_slots_enabled"])
        request.session[self.SAVED_SESSION_KEY] = location.id
        return "handled"

    def _handle_update_location_capacity(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        location = self._resolve_location(request)
        if location is None:
            return "handled"
        form = PickupLocationTimeSlotsForm(request.POST, instance=location, tenant=tenant)
        if not form.is_valid():
            self._add_form_errors(request, form)
            return "handled"
        location.slot_capacity_override = form.cleaned_data["slot_capacity_override"]
        location.save(update_fields=["slot_capacity_override"])
        return None

    def _handle_generate_slots(self, request: HttpRequest) -> str | None:
        """Genereer blokken voor de hele week uit de openingstijden van een locatie."""
        tenant = request.tenant  # type: ignore[attr-defined]
        location = self._resolve_location(request)
        if location is None:
            return "handled"
        form = GenerateSlotsForm(request.POST, tenant=tenant)
        if not form.is_valid():
            self._add_form_errors(request, form)
            return "handled"
        slot_admin.generate_slots_for_week(
            tenant,
            location,
            form.cleaned_data["block_minutes"],
            overwrite=form.cleaned_data["overwrite"],
        )
        messages.success(request, _("Blokken gegenereerd."))
        return "handled"

    def _handle_quickstart(self, request: HttpRequest) -> str | None:
        """Een-klik startpunt: vul de hele week @ 60 min uit de openingstijden.

        Hergebruikt ``generate_slots_for_week`` zonder ``overwrite``, dus een knutsel-POST
        op een locatie die al blokken heeft overschrijft niets ongevraagd (no-op per dag).
        """
        tenant = request.tenant  # type: ignore[attr-defined]
        location = self._resolve_location(request)
        if location is None:
            return "handled"
        slot_admin.generate_slots_for_week(tenant, location, 60)
        messages.success(request, _("Week ingevuld met blokken van 60 minuten."))
        return "handled"

    def _handle_copy_day(self, request: HttpRequest) -> str | None:
        """Neem de blokken van een andere weekdag over voor deze locatie."""
        tenant = request.tenant  # type: ignore[attr-defined]
        location = self._resolve_location(request)
        if location is None:
            return "handled"
        form = CopyDayForm(request.POST, tenant=tenant)
        if not form.is_valid():
            self._add_form_errors(request, form)
            return "handled"
        d = form.cleaned_data
        if d["source_weekday"] == d["target_weekday"]:
            messages.error(request, _("Bron- en doeldag zijn gelijk; niets overgenomen."))
            return "handled"
        slot_admin.copy_slots_from_day(
            tenant,
            location,
            d["source_weekday"],
            d["target_weekday"],
            overwrite=d["overwrite"],
        )
        messages.success(request, _("Blokken overgenomen."))
        return "handled"

    def _handle_create_slot(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        location = self._resolve_location(request)
        if location is None:
            return "handled"
        form = PickupSlotForm(request.POST, tenant=tenant, location=location)
        if not form.is_valid():
            self._add_form_errors(request, form)
            return "handled"
        d = form.cleaned_data
        slot_admin.create_slot(
            tenant, location, d["weekday"], d["start_time"], d["end_time"], d["capacity_override"]
        )
        messages.success(request, _("Tijdsblok toegevoegd."))
        return "handled"

    def _handle_update_slot(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        ref = SlotRefForm(request.POST, tenant=tenant)
        if not ref.is_valid() or ref.slot is None:
            messages.error(request, _("Tijdsblok niet gevonden."))
            return "handled"
        slot = ref.slot
        form = PickupSlotForm(
            request.POST, tenant=tenant, location=slot.location, instance_pk=slot.pk
        )
        if not form.is_valid():
            self._add_form_errors(request, form)
            return "handled"
        d = form.cleaned_data
        slot_admin.update_slot(
            slot, d["weekday"], d["start_time"], d["end_time"], d["capacity_override"]
        )
        messages.success(request, _("Tijdsblok bijgewerkt."))
        return "handled"

    def _handle_delete_slot(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        ref = SlotRefForm(request.POST, tenant=tenant)
        if not ref.is_valid() or ref.slot is None:
            messages.error(request, _("Tijdsblok niet gevonden."))
            return "handled"
        slot_admin.delete_slot(ref.slot)
        messages.success(request, _("Tijdsblok verwijderd."))
        return "handled"
