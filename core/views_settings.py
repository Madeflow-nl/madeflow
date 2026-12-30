"""Settings router and log_support_click helper.

SettingsRouterView dispatches /settings/<tab>/ to dedicated tab views
registered in TAB_REGISTRY. All 13 POST-handling tabs are migrated;
the FAQ tab (read-only, API-driven) uses a FaqSettingsView that only
renders the template.
"""

from __future__ import annotations

from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy
from django.views import View
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from announcements.views_settings import MededelingenSettingsView
from branding.views_settings import SocialsSettingsView, UitstralingSettingsView
from branding.views_settings_teksten import TekstenSettingsView
from core.forms import OAuthResultForm, SupportClickForm, SupportQuestionForm
from core.mixins import BackofficeLoginRequiredMixin, RoleRequiredMixin, role_required
from core.models import SupportClick, TenantStaff
from core.services.instellingen_status import open_punten
from core.services.support_service import send_support_question
from core.settings_index import index_voor
from core.views_settings_bedrijf import (
    BedrijfSettingsView,
    FacturatieSettingsView,
    JuridischSettingsView,
    ProductenSettingsView,
)
from core.views_settings_beveiliging import BeveiligingSettingsView
from core.views_settings_boekhouding import BoekhoudingSettingsView
from core.views_settings_deegpotten import DeegpottenSettingsView
from core.views_settings_google import GoogleSettingsView
from core.views_settings_medewerkers import MedewerkersSettingsView
from core.views_settings_tijdsblokken import TijdsblokkenSettingsView
from integrations.views.vervoerder_kaart import KoppelingenSettingsView
from kassa.views_settings import KassaSettingsView
from kassa.views_settings_bonprinters import BonprintersSettingsView
from orders.views_settings import BestelprocessSettingsView, LocatiesSettingsView
from pages.views_settings import PaginasSettingsView
from payments.views_settings import BetalingenSettingsView
from production.views_settings import (
    BereidingSettingsView,
    PrintSettingsView,
    RecepturenSettingsView,
)
from products.views_settings import PrijscategorieenSettingsView
from promotions.views_settings import PromoCodesSettingsView
from recipes.views_settings import ReceptcategorieenSettingsView
from vouchers.views_settings import VoucherSettingsView
from website_agenda.views_settings import WebsiteAgendaSettingsView

from .views_settings_base import SettingsTabView


class FaqSettingsView(SettingsTabView):
    """FAQ tab is read-only (managed via API endpoints in shop.views.faq_api)."""

    tab_slug = "faq"

    def handle_post(self, request: HttpRequest) -> str | None:
        return None


TAB_REGISTRY: dict[str, type[SettingsTabView]] = {
    "uitstraling": UitstralingSettingsView,
    "teksten": TekstenSettingsView,
    "paginas": PaginasSettingsView,
    "socials": SocialsSettingsView,
    "faq": FaqSettingsView,
    "mededelingen": MededelingenSettingsView,
    "agenda": WebsiteAgendaSettingsView,
    "actiecodes": PromoCodesSettingsView,
    "bestelproces": BestelprocessSettingsView,
    "prijscategorieen": PrijscategorieenSettingsView,
    "locaties": LocatiesSettingsView,
    "tijdsblokken": TijdsblokkenSettingsView,
    "bedrijf": BedrijfSettingsView,
    "facturatie": FacturatieSettingsView,
    "boekhouding": BoekhoudingSettingsView,
    "google": GoogleSettingsView,
    "betalingen": BetalingenSettingsView,
    "koppelingen": KoppelingenSettingsView,
    "juridisch": JuridischSettingsView,
    "producten": ProductenSettingsView,
    "medewerkers": MedewerkersSettingsView,
    "beveiliging": BeveiligingSettingsView,
    "kassa": KassaSettingsView,
    "bonprinters": BonprintersSettingsView,
    "cadeaubonnen": VoucherSettingsView,
    "pakbon": PrintSettingsView,
    "recepturen": RecepturenSettingsView,
    "receptcategorieen": ReceptcategorieenSettingsView,
    "deegpotten": DeegpottenSettingsView,
    "bereiding": BereidingSettingsView,
}


def _feature_aan(request: HttpRequest, tab: str) -> bool:
    """False als deze tab achter een feature-vlag zit die uit staat."""
    tenant = request.tenant  # type: ignore[attr-defined]
    for groep in SettingsTabView.SETTINGS_SIDEBAR:
        for rij in groep["tabs"]:
            if rij["slug"] == tab and "feature" in rij:
                return bool(getattr(tenant, rij["feature"], False))
    return True


#: Eén regel uitleg per groep, in de volgorde van SETTINGS_SIDEBAR (COMMIT_17).
_GROEP_UITLEG = (
    gettext_lazy("Hoe je winkel eruitziet en wat erop staat."),
    gettext_lazy("Wanneer en waar klanten kunnen bestellen en ophalen."),
    gettext_lazy("Alles over geld binnenkrijgen, op één plek."),
    gettext_lazy("De kassa aan de balie en alles wat er geprint wordt."),
    gettext_lazy("Hoe recepten in de bakkerij worden ingedeeld en gepland."),
    gettext_lazy("Wie je bent en wie er mag meekijken."),
)


def _overzicht(request: HttpRequest) -> HttpResponse:
    """/settings/: zes tegels met de tabs per groep en wat nog ingericht moet worden."""
    tenant = request.tenant  # type: ignore[attr-defined]
    punten = open_punten(tenant)
    uitleg = dict(
        zip([g["label"] for g in SettingsTabView.SETTINGS_SIDEBAR], _GROEP_UITLEG, strict=True)
    )
    tegels = []
    for ruw, groep in zip(
        SettingsTabView.SETTINGS_SIDEBAR, SettingsTabView.sidebar_for(tenant), strict=False
    ):
        slugs = {tab["slug"] for tab in groep["tabs"]}
        tegels.append(
            {
                "label": groep["label"],
                "uitleg": uitleg[ruw["label"]],
                "tabs": groep["tabs"],
                "open": [p for p in punten if p.tab in slugs],
            }
        )
    index = index_voor(tenant, superuser=bool(getattr(request.user, "is_superuser", False)))
    return render(
        request,
        "settings/overzicht.html",
        {"tegels": tegels, "tenant": tenant, "zoekindex": index},
    )


class SettingsRouterView(BackofficeLoginRequiredMixin, RoleRequiredMixin, View):
    """Thin router that dispatches /settings/<tab>/ to the right tab view.

    Auth is checked here. Individual tab views do NOT need auth mixins.
    """

    required_role = TenantStaff.ROLE_OWNER

    _OAUTH_PROVIDER_LABELS = {
        "moneybird": "Moneybird",
        "exact": "Exact Online",
        "google": "Google",
    }

    def get(self, request: HttpRequest, tab: str | None = None) -> HttpResponse:
        self._notify_oauth_result(request)
        if tab is None:
            return _overzicht(request)
        return self._route(request, tab)

    def _notify_oauth_result(self, request: HttpRequest) -> None:
        """Toon de toast voor een cross-domain OAuth-callback-redirect.

        De boekhoud-callback draait op madeflow.nl en kan zijn ``messages.*`` niet
        cross-domain tonen (per-host sessie). Hij geeft het resultaat mee via
        ``?koppeling=<provider>&status=<resultaat>``; hier (op het tenant-domein,
        in de juiste sessie) zetten we de message alsnog. Fail-closed via
        ``OAuthResultForm``: bij onbekende/ontbrekende waarden geen toast.
        """
        form = OAuthResultForm(request.GET)
        if not form.is_valid():
            return
        label = self._OAUTH_PROVIDER_LABELS[form.cleaned_data["koppeling"]]
        if form.cleaned_data["status"] == "gelukt":
            messages.success(request, gettext("%(label)s succesvol gekoppeld!") % {"label": label})
        else:
            messages.error(
                request,
                gettext("%(label)s koppeling is mislukt. Probeer het opnieuw.") % {"label": label},
            )

    def post(self, request: HttpRequest, tab: str | None = None) -> HttpResponse:
        tab = tab or "uitstraling"
        return self._route(request, tab)

    def _route(self, request: HttpRequest, tab: str) -> HttpResponse:
        if tab == "print":
            # Backwards-compat na slug-rename print -> pakbon (zie
            # docs/features/pakbon-sortering.md). Geldt voor GET en POST.
            return redirect("core:settings_tab", tab="pakbon", permanent=True)
        if tab not in SettingsTabView.VALID_TABS:
            return redirect("core:settings_tab", tab="uitstraling")
        view_class = TAB_REGISTRY.get(tab)
        if view_class is None:
            return redirect("core:settings_tab", tab="uitstraling")
        if not _feature_aan(request, tab):
            # Een tab achter een feature-vlag bestaat niet voor een bakkerij die
            # hem uit heeft staan; anders is de zijbalk eerlijk maar de URL niet.
            return redirect("core:settings_tab", tab="uitstraling")
        response = view_class.as_view()(request)
        assert isinstance(response, HttpResponse)
        return response


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
def log_support_click(request: HttpRequest) -> JsonResponse:
    """Log a WhatsApp support button click with 60-second deduplication."""
    assert request.user.is_authenticated  # guaranteed by @login_required(login_url="/login/")
    tenant = request.tenant  # type: ignore[attr-defined]
    form = SupportClickForm(request.POST, tenant=tenant)
    if not form.is_valid():
        return JsonResponse({"ok": False})
    page_path = form.cleaned_data.get("page_path", "")

    cutoff = timezone.now() - timedelta(seconds=60)
    already_logged = SupportClick.objects.filter(
        user=request.user,
        tenant=tenant,
        page_path=page_path,
        created_at__gte=cutoff,
    ).exists()

    if not already_logged:
        SupportClick.objects.create(user=request.user, tenant=tenant, page_path=page_path)

    return JsonResponse({"ok": True})


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@ratelimit(key="user", rate="10/h", method="POST", block=True)  # type: ignore[untyped-decorator]
def submit_support_question(request: HttpRequest) -> JsonResponse:
    """Verstuur een supportvraag uit de support-modal naar MadeFlow-support."""
    assert request.user.is_authenticated  # guaranteed by @login_required(login_url="/login/")
    tenant = request.tenant  # type: ignore[attr-defined]
    form = SupportQuestionForm(request.POST, tenant=tenant)
    if not form.is_valid():
        return JsonResponse({"ok": False}, status=400)

    sent = send_support_question(
        tenant=tenant,
        user=request.user,
        message=form.cleaned_data["message"],
        page_path=form.cleaned_data.get("page_path", ""),
    )
    return JsonResponse({"ok": sent}, status=200 if sent else 502)
