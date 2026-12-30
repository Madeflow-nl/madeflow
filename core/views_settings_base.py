"""Base class for settings tab views.

Provides shared context (sidebar, tenant, brandkit), template rendering,
and POST error handling. Each tab inherits from SettingsTabView and
overrides get_tab_context() and handle_post().

Auth is handled by SettingsRouterView, not by tab views.
"""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext, gettext_noop
from django.views import View

from branding.models import BrandKit


class SettingsTabView(View):
    """Base class for individual settings tabs.

    Auth is NOT on this class - SettingsRouterView handles authentication
    and authorization before dispatching to tab views. Subclasses should
    NOT add auth mixins.
    """

    tab_slug: str = ""
    template_name = "settings/settings.html"

    # Zes groepen per vraag van de bakker (PLAN_BACKOFFICE_OPRUIMEN COMMIT_16, de productowner 29 nov 2026).
    # De slugs (en dus de adressen /settings/<slug>/) zijn ongewijzigd.
    SETTINGS_SIDEBAR: list[dict[str, Any]] = [
        {
            "label": gettext_noop("Webshop & website"),
            "tabs": [
                {"slug": "uitstraling", "name": gettext_noop("Uitstraling")},
                {"slug": "teksten", "name": gettext_noop("Teksten")},
                {"slug": "paginas", "name": gettext_noop("Pagina's")},
                {"slug": "socials", "name": gettext_noop("Sociale media")},
                {"slug": "faq", "name": gettext_noop("Veelgestelde vragen")},
                {"slug": "producten", "name": gettext_noop("Producten")},
                {"slug": "mededelingen", "name": gettext_noop("Mededelingen")},
                {
                    "slug": "agenda",
                    "name": gettext_noop("Agenda (website)"),
                    "feature": "website_agenda_enabled",
                },
                {
                    "slug": "actiecodes",
                    "name": gettext_noop("Actiecodes"),
                    "feature": "promo_codes_enabled",
                },
            ],
        },
        {
            "label": gettext_noop("Bestellen & ophalen"),
            "tabs": [
                {"slug": "bestelproces", "name": gettext_noop("Bestelproces")},
                {"slug": "locaties", "name": gettext_noop("Locaties")},
                {"slug": "tijdsblokken", "name": gettext_noop("Tijdsblokken voor afhaal")},
                {"slug": "prijscategorieen", "name": gettext_noop("Prijscategorieën")},
            ],
        },
        {
            "label": gettext_noop("Betalen & factureren"),
            "tabs": [
                {"slug": "betalingen", "name": gettext_noop("Betalingen")},
                {"slug": "facturatie", "name": gettext_noop("Facturatie")},
                {"slug": "boekhouding", "name": gettext_noop("Boekhouding")},
            ],
        },
        {
            "label": gettext_noop("Kassa & printers"),
            "tabs": [
                {"slug": "kassa", "name": gettext_noop("Kassa")},
                {"slug": "bonprinters", "name": gettext_noop("Bonprinters")},
                {"slug": "cadeaubonnen", "name": gettext_noop("Cadeaubonnen")},
                {"slug": "pakbon", "name": gettext_noop("Pakbon")},
            ],
        },
        {
            "label": gettext_noop("Productie"),
            "tabs": [
                {"slug": "recepturen", "name": gettext_noop("Recepturen")},
                {"slug": "receptcategorieen", "name": gettext_noop("Receptcategorieën")},
                {
                    "slug": "deegpotten",
                    "name": gettext_noop("Deegpotten"),
                    "feature": "dough_pool_enabled",
                },
                {"slug": "bereiding", "name": gettext_noop("Bereidingsdagen")},
            ],
        },
        {
            "label": gettext_noop("Bedrijf & team"),
            "tabs": [
                {"slug": "bedrijf", "name": gettext_noop("Bedrijf")},
                {"slug": "google", "name": gettext_noop("Google")},
                {"slug": "medewerkers", "name": gettext_noop("Medewerkers")},
                {"slug": "beveiliging", "name": gettext_noop("Beveiliging")},
                {"slug": "juridisch", "name": gettext_noop("Juridisch")},
                {"slug": "koppelingen", "name": gettext_noop("Koppelingen")},
            ],
        },
    ]

    VALID_TABS: list[str] = [tab["slug"] for group in SETTINGS_SIDEBAR for tab in group["tabs"]]

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        """Override per tab - return tab-specific template context."""
        return {}

    @classmethod
    def sidebar_for(cls, tenant: Any) -> list[dict[str, Any]]:
        """De zijbalk zonder de tabs waarvan de feature-vlag uit staat.

        Een tab met een ``feature``-key hoort bij een functie die niet elke
        bakkerij aan heeft. Hem tonen zou een lege pagina beloven; hem hier
        wegfilteren houdt de zijbalk eerlijk. De rol-gate blijft in de template,
        want die hangt aan de ingelogde persoon en niet aan de bakkerij.
        """
        groepen = []
        for groep in cls.SETTINGS_SIDEBAR:
            tabs = [
                tab
                for tab in groep["tabs"]
                if "feature" not in tab or getattr(tenant, tab["feature"], False)
            ]
            if tabs:
                groepen.append(
                    {
                        **groep,
                        "label": gettext(groep["label"]),
                        "tabs": [{**tab, "name": gettext(tab["name"])} for tab in tabs],
                    }
                )
        return groepen

    def get(self, request: HttpRequest, **kwargs: Any) -> HttpResponse:
        """Render settings page with shared + tab-specific context."""
        tenant = request.tenant  # type: ignore[attr-defined]
        context: dict[str, Any] = {
            "active_tab": self.tab_slug,
            "sidebar_groups": [
                # Op telefoon toont de strook alleen de tabs van de eigen groep (COMMIT_17).
                {**g, "actief": any(t["slug"] == self.tab_slug for t in g["tabs"])}
                for g in self.sidebar_for(tenant)
            ],
            "tenant": tenant,
            "brandkit": BrandKit.load(tenant),
        }
        context.update(self.get_tab_context(request))
        return render(request, self.template_name, context)

    def handle_post(self, request: HttpRequest) -> str | None:
        """Override per tab. Return None for default success message,
        return 'handled' to suppress it (tab set its own message)."""
        raise NotImplementedError

    def post(self, request: HttpRequest, **kwargs: Any) -> HttpResponse:
        """Handle POST with shared error handling and redirect."""
        try:
            result = self.handle_post(request)
            if result is None:
                messages.success(request, gettext("Instellingen opgeslagen"))
        except (ValueError, ValidationError) as e:
            messages.error(request, gettext("Fout bij opslaan: %(fout)s") % {"fout": e})
        return redirect("core:settings_tab", tab=self.tab_slug)
