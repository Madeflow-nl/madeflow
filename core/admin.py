"""
Admin configuration for core app.
"""

from __future__ import annotations

import logging
from typing import Any

from axes.decorators import axes_dispatch
from django.contrib import admin
from django.contrib.admin import sites as admin_sites_module
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import path
from django_ratelimit.decorators import ratelimit

from core.models import AuditLog, MaintenanceRun, MaintenanceState, SupportClick, Tenant
from core.services.maintenance import get_state

from .models import MaintenanceTools

logger = logging.getLogger(__name__)


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Read-only admin voor de generieke AuditLog (PLAN_ORDER_WIJZIGING COMMIT_11)."""

    list_display = ("timestamp", "tenant", "actor_type", "actor_user", "action", "_target")
    list_filter = ("actor_type", "tenant", "action")
    search_fields = ("action", "target_id")
    readonly_fields = (
        "tenant",
        "target_content_type",
        "target_id",
        "actor_user",
        "actor_type",
        "action",
        "field_changes",
        "timestamp",
    )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def _target(self, obj: AuditLog) -> str:
        return f"{obj.target_content_type.model}#{obj.target_id}"

    _target.short_description = "Target"  # type: ignore[attr-defined]


class TenantFilteredAdminMixin:
    """Mixin that filters admin querysets and FK widgets by request.tenant.

    Apply to any ModelAdmin whose model has a ``tenant`` ForeignKey so that
    superusers only see data for the tenant whose domain they are visiting.
    """

    def get_queryset(self, request: HttpRequest) -> Any:
        qs = super().get_queryset(request)  # type: ignore[misc]
        tenant = getattr(request, "tenant", None)
        if tenant and hasattr(self.model, "tenant"):  # type: ignore[attr-defined]
            qs = qs.filter(tenant=tenant)
        return qs

    def formfield_for_foreignkey(
        self, db_field: Any, request: HttpRequest | None, **kwargs: Any
    ) -> Any:
        if request is not None:
            tenant = getattr(request, "tenant", None)
            if tenant and hasattr(db_field.related_model, "tenant"):
                kwargs["queryset"] = db_field.related_model.objects.filter(tenant=tenant)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)  # type: ignore[misc]


class PlatformAdminSite(admin.AdminSite):
    """Admin site alleen toegankelijk voor platform admins (superusers)."""

    site_header = "MadeFlow Platform Admin"
    site_title = "MadeFlow Admin"
    index_title = "Beheer"

    def has_permission(self, request: HttpRequest) -> bool:
        return bool(request.user.is_active and request.user.is_superuser)

    def get_urls(self) -> list[Any]:
        """Vervangt de kale ``login``-URL door een axes+ratelimit-beschermde variant.

        ``AdminSite.login`` zit standaard NIET achter ``axes_dispatch`` of
        ``@ratelimit`` (in tegenstelling tot ``/login/`` en de kassa-login), en
        ``/admin/`` staat op élke tenant-host (``bakery_backoffice/urls.py``).
        Zonder deze wrap is onbeperkt wachtwoorden raden op ``/admin/login/``
        mogelijk (docs/audit/REDTEAM_2026-08-19.md R2).

        ``get_urls()`` overriden i.p.v. de ``login``-method zelf decoreren:
        ``self.login`` is hier al een gebonden methode, dus ``axes_dispatch``
        en ``ratelimit`` zien de echte ``HttpRequest`` als eerste argument
        (decoreren op class-niveau zou ``self`` als "request" doorgeven).
        """
        urls = super().get_urls()
        protected_login = ratelimit(key="ip", rate="20/h", method="POST", block=True)(
            axes_dispatch(self.login)
        )
        for index, pattern in enumerate(urls):
            if getattr(pattern, "name", None) == "login":
                urls[index] = path("login/", protected_login, name="login")
                break
        return urls


platform_admin = PlatformAdminSite(name="admin")

# Replace the default admin site so all apps register on platform_admin
admin.site = platform_admin
admin_sites_module.site = platform_admin


@admin.register(MaintenanceState)
class MaintenanceStateAdmin(admin.ModelAdmin[MaintenanceState]):
    """Admin for MaintenanceState (read-only, singleton)."""

    def get_model_perms(self, request: HttpRequest) -> dict[str, bool]:
        return {}

    list_display = [
        "write_locked",
        "locked_reason",
        "locked_at",
        "locked_by",
    ]
    readonly_fields = ["created_at", "updated_at"]

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: MaintenanceState | None = None
    ) -> bool:
        return False


@admin.register(MaintenanceRun)
class MaintenanceRunAdmin(admin.ModelAdmin[MaintenanceRun]):
    """Admin for MaintenanceRun logs."""

    def get_model_perms(self, request: HttpRequest) -> dict[str, bool]:
        return {}

    list_display = ["action_type", "user", "started_at", "completed_at", "success"]
    list_filter = ["action_type", "success", "started_at"]
    readonly_fields = [
        "action_type",
        "user",
        "started_at",
        "completed_at",
        "success",
        "error_message",
        "params",
        "results",
    ]
    search_fields = ["error_message"]

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: MaintenanceRun | None = None
    ) -> bool:
        return False


@login_required(login_url="/login/")
def maintenance_tools(request: HttpRequest) -> HttpResponse:
    """Maintenance/Data Tools admin page."""
    if not request.user.is_superuser:
        raise PermissionDenied

    tenant = getattr(request, "tenant", None)
    state = get_state(tenant) if tenant else MaintenanceState(write_locked=False)

    # Get database info
    db_conn = connection
    db_name = db_conn.settings_dict.get("NAME", "Unknown")
    db_engine = db_conn.settings_dict.get("ENGINE", "Unknown")

    # Get recent maintenance runs
    maintenance_runs = MaintenanceRun.objects.all()[:10]

    context = {
        "state": state,
        "db_name": db_name,
        "db_engine": db_engine,
        "has_perm": request.user.is_superuser,
        "maintenance_runs": maintenance_runs,
    }

    return render(request, "admin/maintenance_tools.html", context)


@admin.register(MaintenanceTools)
class MaintenanceToolsAdmin(admin.ModelAdmin[MaintenanceTools]):
    def get_model_perms(self, request: HttpRequest) -> dict[str, bool]:
        # zichtbaar als sidebar item voor staff users
        return {"view": True} if request.user.is_active and request.user.is_staff else {}

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: MaintenanceTools | None = None
    ) -> bool:
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: MaintenanceTools | None = None
    ) -> bool:
        return False

    def changelist_view(
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:
        return redirect("admin_maintenance_tools")


@admin.register(SupportClick)
class SupportClickAdmin(admin.ModelAdmin[SupportClick]):
    """Admin for SupportClick logs (read-only)."""

    list_display = ["user", "tenant", "page_path", "created_at"]
    list_filter = ["tenant", "created_at"]
    readonly_fields = ["user", "tenant", "page_path", "created_at"]
    ordering = ["-created_at"]

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: SupportClick | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: SupportClick | None = None) -> bool:
        return False


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin[Tenant]):
    """Admin for Tenant (singleton)."""

    fieldsets = (
        (
            "Basis",
            {
                "fields": (
                    "name",
                    "slug",
                    "is_active",
                    "live_sinds",
                    "domain",
                    "order_prefix",
                )
            },
        ),
        (
            "Bestelopties",
            {
                "fields": (
                    "fulfilment_mode",
                    "cutoff_time",
                    "free_shipping_threshold",
                )
            },
        ),
        (
            "Bezorging",
            {
                "fields": (
                    "delivery_area_text",
                    "delivery_day_text",
                ),
                "description": "Informatie over het bezorggebied, getoond op de homepage.",
            },
        ),
        (
            "Bedrijfsgegevens",
            {
                "fields": (
                    "company_name",
                    "company_address",
                    "company_postcode",
                    "company_city",
                    "company_phone",
                    "kvk_number",
                    "btw_number",
                    "iban",
                    "notification_email",
                    "wikidata_url",
                ),
            },
        ),
        (
            "Winkel nog dicht",
            {
                "fields": ("winkel_dicht",),
                "description": (
                    "Webshop dicht: bezoekers gaan naar het eigen domein. De eigenaar bedient "
                    "dit normaal in Instellingen, Bestelproces."
                ),
            },
        ),
        (
            "Website op het hoofddomein",
            {
                "fields": ("website_op_hoofddomein",),
                "description": (
                    "Alleen bij de bestelmodule. Na aanzetten het domein in Cloudflare naar de "
                    "tunnel zetten (runbook homepage)."
                ),
            },
        ),
        (
            "Winkelpagina's op het hoofddomein",
            {
                "fields": ("winkel_op_hoofddomein",),
                "description": (
                    "ADR-0016. Uitzetten verhuist canonical, feed, sitemap en IndexNow naar het "
                    "bestel-domein. Volgorde: eerst dit vinkje uit, daarna de 301 op de website. "
                    "Terug: eerst de proxy op de website terug, dan dit vinkje aan."
                ),
            },
        ),
        (
            "Afzender",
            {
                "fields": ("afzender_naam", "afzender_lokaal"),
                "description": (
                    "Eigen afzender in mails, bijv. Sanne van De Korenschoof <sanne@...>. Geldt "
                    "alleen als de bakkerij een eigen, geverifieerd verzenddomein heeft; "
                    "anders blijft het bestelling@."
                ),
            },
        ),
        (
            "Boekhoudkoppeling",
            {
                "fields": ("accounting_enabled",),
                "description": "MadeFlow feature gate. Zet aan als de bakker betaalt voor boekhoudkoppeling.",
            },
        ),
        (
            "Vraagvoorspeller",
            {
                "fields": ("forecasting_enabled",),
                "description": "MadeFlow feature gate. Zet aan als de bakker de vraagvoorspeller afneemt.",
            },
        ),
        (
            "Offline werken",
            {
                "fields": ("offline_lezen_enabled", "offline_kassa_enabled"),
                "description": (
                    "MadeFlow feature gates. Offline lezen: bestellingen en bakplanning in "
                    "de backoffice blijven leesbaar. Offline kassa: contant en pin zonder "
                    "terminal afrekenen zonder verbinding, later doorgestuurd."
                ),
            },
        ),
        (
            "Website-thema",
            {
                "fields": ("website_theme_enabled", "website_zonder_bestelknop"),
                "description": (
                    "MadeFlow feature gate. Zet aan om de tenant-website in het "
                    "nieuwe thema te tonen: blokken in plaats van vrije HTML, in de "
                    "kleuren van de bakkerij. Uit = de bestaande webshop-opmaak."
                ),
            },
        ),
        (
            "Lokale apparaten",
            {
                "fields": ("oven_screen_enabled", "pakbon_print_enabled"),
                "description": (
                    "Koppelingen voor apparaten in de bakkerij zelf. Zet alleen aan "
                    "als er een ovenscherm of een print-agent staat; daarna meld je "
                    "het apparaat aan met provision_oven_screen of "
                    "provision_pakbon_print_agent."
                ),
            },
        ),
        (
            "Automatische deegcap",
            {
                "fields": ("dough_pool_enabled",),
                "description": (
                    "MadeFlow feature gate. Zet aan als de bakker de automatische "
                    "deegcap afneemt: kilo's per basisdeeg in plaats van een plafond "
                    "per product."
                ),
            },
        ),
        (
            "Automatische incasso",
            {
                "fields": ("direct_debit_enabled",),
                "description": (
                    "MadeFlow feature gate. Zet aan als de bakker automatische incasso "
                    "op vaste bestellingen afneemt (Mollie-profiel met iDEAL en "
                    "SEPA-incasso vereist)."
                ),
            },
        ),
        (
            "Bitcoin (BTCPay)",
            {
                "fields": ("bitcoin_enabled",),
                "description": (
                    "MadeFlow feature gate. Zet aan als de bakker bitcoin als "
                    "betaalmethode afneemt (eigen BTCPay-store vereist)."
                ),
            },
        ),
        (
            "Agenda op de website",
            {
                "fields": ("website_agenda_enabled",),
                "description": (
                    "Zet aan als de bakkerij een eigen website heeft die de agenda toont. "
                    "Uit = de tab Agenda (website) is weg en de openbare feed bestaat niet."
                ),
            },
        ),
        (
            "Biologische administratie",
            {
                "fields": ("organic_admin_enabled",),
                "description": (
                    "Zet aan voor een biologisch gecertificeerde bakkerij: massabalans, "
                    "trace en bio-certificaten. Uit = die pagina's bestaan niet; inkoop "
                    "en leveringen blijven werken."
                ),
            },
        ),
        (
            "Winkelvoorraad",
            {
                "fields": ("winkelvoorraad_aan",),
                "description": (
                    "Zet aan voor een bakkerij met een winkel die bijhoudt wat er ligt: het "
                    "scherm Winkelvoorraad nu in de zijbalk, met tellingen. Uit = geen "
                    "zijbalkitem en de pagina en de API geven 404."
                ),
            },
        ),
        (
            "Actiecodes",
            {
                "fields": ("promo_codes_enabled",),
                "description": (
                    "MadeFlow feature gate. Zet aan als de bakker actiecodes in de webshop "
                    "afneemt; de bakker beheert de codes daarna zelf in Instellingen."
                ),
            },
        ),
        (
            "Ophaalpunt QR (self-service)",
            {
                "fields": ("selfservice_pickup_enabled",),
                "description": (
                    "MadeFlow feature gate. Klant rekent zelf af aan een ophaalpunt via een "
                    "statische QR. De bakker beheert dit normaal in de backoffice."
                ),
            },
        ),
        (
            "Google Reviews",
            {
                "fields": ("google_place_id",),
                "description": (
                    "Vul het Google Maps Place ID in om reviews op de homepage te tonen. "
                    "Zoek de bakkerij op Google Maps, klik op 'Share' en kopieer het Place ID "
                    "uit de URL (na 'place/')."
                ),
            },
        ),
        (
            "Metadata",
            {
                "fields": ("created_at", "updated_at"),
                "classes": ("collapse",),
            },
        ),
    )

    readonly_fields = ("created_at", "updated_at")

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Disable 'Add' button if instance already exists."""
        try:
            return not Tenant.objects.exists()
        except Exception:
            logger.warning("tenant_admin_has_add_permission_check_failed", exc_info=True)
            return True

    def has_delete_permission(self, request: HttpRequest, obj: Tenant | None = None) -> bool:
        """Disable delete to maintain singleton."""
        return False

    def changelist_view(
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:
        """Redirect to edit view if instance exists."""
        try:
            instance = Tenant.objects.first()
            if instance is not None:
                from django.urls import reverse

                return redirect(reverse("admin:core_tenant_change", args=[instance.pk]))
        except Exception:
            logger.warning("tenant_admin_changelist_redirect_failed", exc_info=True)
        return super().changelist_view(request, extra_context)
