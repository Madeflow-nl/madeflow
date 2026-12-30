"""
Admin interface for shop models.
"""

from __future__ import annotations

from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest

from core.admin import TenantFilteredAdminMixin

from .models import FaqItem, KennisArtikel, KennisVraag, WorkshopAanvraag


@admin.register(FaqItem)
class FaqItemAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[FaqItem]):
    """Admin interface for FAQ items."""

    list_display = ["question", "sort_order", "is_active", "tenant"]
    list_editable = ["sort_order", "is_active"]
    list_filter = ["is_active", "tenant"]
    search_fields = ["question", "answer"]
    ordering = ["sort_order"]

    fieldsets = (
        (
            None,
            {
                "fields": ("tenant", "question", "answer"),
            },
        ),
        (
            "Weergave",
            {
                "fields": ("sort_order", "is_active"),
            },
        ),
    )

    def get_queryset(self, request: HttpRequest) -> QuerySet[FaqItem]:
        """Order by sort_order in admin list."""
        qs: QuerySet[FaqItem] = super().get_queryset(request).select_related("tenant")
        return qs


@admin.register(WorkshopAanvraag)
class WorkshopAanvraagAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[WorkshopAanvraag]):
    """Admin interface voor workshop-aanvragen."""

    list_display = ["naam", "email", "created_at", "afgehandeld"]
    list_filter = ["afgehandeld", "created_at"]
    search_fields = ["naam", "email", "opmerking"]
    readonly_fields = ["created_at"]
    list_editable = ["afgehandeld"]


@admin.register(KennisVraag)
class KennisVraagAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[KennisVraag]):
    """Vraagpagina's; inlezen gaat normaal via ``vul_kennisvragen``."""

    list_display = ["vraag", "onderwerp", "volgorde", "gepubliceerd", "tenant"]
    list_filter = ["gepubliceerd", "onderwerp", "tenant"]
    search_fields = ["vraag", "antwoord", "slug"]
    filter_horizontal = ["producten"]


@admin.register(KennisArtikel)
class KennisArtikelAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[KennisArtikel]):
    """Artikelen in de kennisrubriek; inlezen gaat normaal via ``vul_kennisartikelen``."""

    list_display = ["titel", "slug", "onderwerp", "gepubliceerd", "tenant"]
    list_filter = ["gepubliceerd", "onderwerp", "tenant"]
    search_fields = ["titel", "tekst", "slug"]
