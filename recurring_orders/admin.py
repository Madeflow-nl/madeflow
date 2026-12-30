"""Minimaal admin voor staff-debug. ScheduleOrderLink is intern, niet geregistreerd."""

from __future__ import annotations

from django.contrib import admin
from django.http import HttpRequest

from recurring_orders.models import (
    OrderSchedule,
    ScheduleRunException,
    ScheduleTemplate,
    ScheduleTemplateLine,
)


@admin.register(OrderSchedule)
class OrderScheduleAdmin(admin.ModelAdmin[OrderSchedule]):
    list_display = ("tenant", "customer", "frequency", "next_run_date", "is_active")
    list_filter = ("frequency", "is_active")
    search_fields = ("customer__name", "customer__email")
    # COMMIT_8: template_order is deprecated, alleen read-only voor audit.
    readonly_fields = ("template_order",)


class ScheduleTemplateLineInline(admin.TabularInline[ScheduleTemplateLine, ScheduleTemplate]):
    model = ScheduleTemplateLine
    fields = ("product", "quantity", "selected_options")
    readonly_fields = ("product", "quantity", "selected_options")
    extra = 0
    can_delete = False


@admin.register(ScheduleTemplate)
class ScheduleTemplateAdmin(admin.ModelAdmin[ScheduleTemplate]):
    """Read-only registratie - klant-edit komt pas in fase 4 (COMMIT_20)."""

    list_display = ("tenant", "customer", "pickup_location", "payment_method", "created_at")
    list_filter = ("payment_method",)
    search_fields = ("customer__name", "customer__email")
    readonly_fields = (
        "tenant",
        "customer",
        "pickup_location",
        "payment_method",
        "notes",
        "created_at",
        "updated_at",
    )
    inlines = [ScheduleTemplateLineInline]

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_delete_permission(self, request: object, obj: object = None) -> bool:
        return False


@admin.register(ScheduleRunException)
class ScheduleRunExceptionAdmin(admin.ModelAdmin[ScheduleRunException]):
    """Read-only: uitzonderingen ontstaan via de klant en de service, niet in de admin."""

    list_display = ("tenant", "schedule", "run_date", "soort", "created_by_actor", "created_at")
    list_filter = ("soort",)
    search_fields = ("schedule__customer__name", "schedule__customer__email")
    readonly_fields = (
        "tenant",
        "schedule",
        "run_date",
        "soort",
        "regels",
        "created_by_actor",
        "created_at",
        "updated_at",
    )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: ScheduleRunException | None = None
    ) -> bool:
        return False
