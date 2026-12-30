"""De zijbalk van de backoffice als één lijst (PLAN_BACKOFFICE_OPRUIMEN COMMIT_5, 6).

Eén plek voor wat erin staat, voor wie (rolniveau), welke badge en wanneer een item
actief is. ``templates/components/sidebar_nav.html`` rendert alleen; de globale zoekbalk
gebruikt dezelfde lijst om pagina's te vinden. Rolniveaus: kassa 10, medewerker 20,
bakker 30, eigenaar 40 (``TenantStaff.role_level``); superuser 99, demo 40
(``core.context_processors.staff_context``).

Rollen zijn hier zichtbaarheid, geen beveiliging: elke view bewaakt zelf zijn rol.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

if TYPE_CHECKING:
    from django.urls import ResolverMatch

Actief = Callable[["ResolverMatch"], bool]


def _in_namespace(naam: str, behalve: tuple[str, ...] = ()) -> Actief:
    def actief(match: ResolverMatch) -> bool:
        return naam in (match.namespace or "") and match.url_name not in behalve

    return actief


def _url_naam(*namen: str, namespace: str | None = None) -> Actief:
    def actief(match: ResolverMatch) -> bool:
        if namespace is not None and namespace not in (match.namespace or ""):
            return False
        return match.url_name in namen

    return actief


# De boekhoudwizard staat onder /orders/settings/boekhouding/inrichten/ maar hoort bij
# Instellingen, Boekhouding: zijn routenamen beginnen met "setup_wizard".
_WIZARD = "setup_wizard"


def _instellingen(match: ResolverMatch) -> bool:
    naam = match.url_name or ""
    return "settings" in naam or naam.startswith(_WIZARD)


# Markering per onderdeel: de schermen van Facturen en Rapportage staan bij hun eigen
# onderdeel, ook al delen ze de namespace "orders" met Bestellingen. Een nieuw tabblad
# onder Rapportage komt in _RAPPORTAGE; core/tests_navigatie.py bewaakt dat tegen SUBNAV.
_FACTUREN = ("invoice_list", "invoice_detail")
_RAPPORTAGE = (
    "reports",
    "reports_integrity",
    "payout_uitbetalingen",
    "boekhouding_controle",
    "accounting_home_list",
)

_BESTELLINGEN_ACTIEF = _in_namespace(
    "orders",
    behalve=("dashboard", "create", *_FACTUREN, *_RAPPORTAGE),
)


def _bestellingen(match: ResolverMatch) -> bool:
    naam = match.url_name or ""
    if naam.startswith(_WIZARD):
        return False
    # Herhalingen is een tab onder Bestellingen (productowner, 29 nov 2026).
    return _BESTELLINGEN_ACTIEF(match) or naam.startswith("recurring-")


@dataclass(frozen=True)
class MenuItem:
    label: Any
    min_level: int
    url_name: str = ""
    extern: str = ""  # "webshop" of "kassa": adres van de bakkerij, opent een nieuw tabblad
    actief: Actief | None = None
    badge: str = ""  # contextsleutel uit core.context_processors.sidebar_counts
    module: str = ""  # Tenant-veld dat aan moet staan (optioneel onderdeel); leeg = altijd


@dataclass(frozen=True)
class MenuGroep:
    label: Any
    min_level: int
    items: tuple[MenuItem, ...]


#: De knop bovenaan: een actie, geen plek.
KNOP = MenuItem(
    _("Nieuwe bestelling"),
    10,
    "orders:create",
    actief=_url_naam("create", namespace="orders"),
)

#: De werkplekken, in drie groepen (productowner, 29 nov 2026: Vandaag, Assortiment, Klanten & geld).
ZIJBALK: tuple[MenuGroep, ...] = (
    MenuGroep(
        label=_("Vandaag"),
        min_level=0,
        items=(
            MenuItem(
                _("Bestellingen"),
                10,
                "orders:list",
                actief=_bestellingen,
                badge="sidebar_cod_overdue",
            ),
            MenuItem(
                _("Productie"),
                30,
                "production:matrix",
                actief=_in_namespace("production", behalve=("winkelvoorraad",)),
            ),
            MenuItem(
                _("Winkelvoorraad"),
                10,
                "production:winkelvoorraad",
                actief=_url_naam("winkelvoorraad"),
                module="winkelvoorraad_aan",
            ),
        ),
    ),
    MenuGroep(
        label=pgettext_lazy("zijbalk", "Assortiment"),
        min_level=30,
        items=(
            MenuItem(_("Producten"), 30, "products:list", actief=_in_namespace("products")),
            MenuItem(
                _("Recepten"),
                30,
                "recipes:recipe_list",
                actief=_in_namespace("recipes", behalve=("ingredient_list",)),
            ),
            MenuItem(
                _("Ingrediënten"),
                30,
                "recipes:ingredient_list",
                actief=_url_naam("ingredient_list"),
            ),
            MenuItem(
                pgettext_lazy("zijbalk", "Leveringen"),
                30,
                "sourcing:pakbon_wachtrij_page",
                actief=_url_naam("pakbon_wachtrij_page"),
            ),
        ),
    ),
    MenuGroep(
        label=_("Klanten & geld"),
        min_level=20,
        items=(
            MenuItem(_("Klanten"), 20, "customers:list", actief=_in_namespace("customers")),
            MenuItem(
                _("Facturen"),
                40,
                "orders:invoice_list",
                actief=_url_naam(*_FACTUREN, namespace="orders"),
                badge="sidebar_admin_tasks",
            ),
            # Eigenaar: zelfde rol als de pagina zelf (orders/views/reports_page.py).
            MenuItem(
                _("Rapportage"),
                40,
                "orders:reports",
                actief=_url_naam(*_RAPPORTAGE, namespace="orders"),
            ),
        ),
    ),
)

#: Onderaan, bij Support en je naam: wat je zelden nodig hebt of wat een ander scherm opent.
VOET: tuple[MenuItem, ...] = (
    MenuItem(_("Webshop openen"), 20, extern="webshop"),
    MenuItem(_("Kassa openen"), 20, extern="kassa"),
    MenuItem(_("Instellingen"), 40, "core:settings", actief=_instellingen),
)


@dataclass(frozen=True)
class ZichtbaarItem:
    label: Any
    href: str
    actief: bool
    extern: bool
    badge: str


@dataclass(frozen=True)
class ZichtbareGroep:
    label: Any
    items: tuple[ZichtbaarItem, ...]


@dataclass(frozen=True)
class Zijbalk:
    knop: ZichtbaarItem | None
    groepen: tuple[ZichtbareGroep, ...]
    voet: tuple[ZichtbaarItem, ...]


def _href(item: MenuItem, tenant: Any) -> str:
    if item.extern == "webshop":
        return str(tenant.get_shop_url()) if tenant else ""
    if item.extern == "kassa":
        return str(tenant.get_kassa_url()) if tenant else ""
    return reverse(item.url_name)


def item_zichtbaar(item: MenuItem, staff_level: int, tenant: Any) -> bool:
    """Rol hoog genoeg, een extern adres alleen mét bakkerij, en een optioneel onderdeel aan."""
    if staff_level < item.min_level or (item.extern and not tenant):
        return False
    return not item.module or bool(getattr(tenant, item.module, False))


def _zichtbaar(
    items: tuple[MenuItem, ...], staff_level: int, match: ResolverMatch | None, tenant: Any
) -> tuple[ZichtbaarItem, ...]:
    return tuple(
        ZichtbaarItem(
            label=item.label,
            href=_href(item, tenant),
            actief=bool(match is not None and item.actief is not None and item.actief(match)),
            extern=bool(item.extern),
            badge=item.badge,
        )
        for item in items
        if item_zichtbaar(item, staff_level, tenant)
    )


def zijbalk_voor(staff_level: int, match: ResolverMatch | None, tenant: Any) -> Zijbalk:
    """Knop, groepen en voet die dit rolniveau ziet, met per item of hij actief is."""
    knop = _zichtbaar((KNOP,), staff_level, match, tenant)
    groepen = tuple(
        ZichtbareGroep(groep.label, _zichtbaar(groep.items, staff_level, match, tenant))
        for groep in ZIJBALK
        if staff_level >= groep.min_level
    )
    return Zijbalk(
        knop=knop[0] if knop else None,
        groepen=tuple(g for g in groepen if g.items),
        voet=_zichtbaar(VOET, staff_level, match, tenant),
    )


def alle_paginas() -> tuple[MenuItem, ...]:
    """Alle interne bestemmingen uit de zijbalk (voor de globale zoekbalk)."""
    return tuple(
        item for item in (KNOP, *(i for g in ZIJBALK for i in g.items), *VOET) if item.url_name
    )


# --- Subpagina's als tabs onder de paginakop (PLAN_BACKOFFICE_OPRUIMEN COMMIT_7) ---------


@dataclass(frozen=True)
class Tab:
    label: Any
    url_name: str
    min_level: int
    url_names: tuple[str, ...] = ()  # extra url-namen waarop deze tab actief is
    badge: str = ""  # contextsleutel uit core.context_processors.sidebar_counts
    module: str = ""  # Tenant-veld dat aan moet staan (optionele onderdelen)
    alleen_als: Callable[[Any], bool] | None = None  # extra voorwaarde op de tenant


def _verstuurt_per_post(tenant: Any) -> bool:
    if tenant is None:
        return False
    from integrations.services.verzendstap import verstuurt_per_post

    return verstuurt_per_post(tenant)


#: Per onderdeel de subpagina's, in volgorde. Alleen pagina's: acties (een pdf, een
#: export) zijn knoppen in de kop, geen tabs (productowner, 29 nov 2026).
SUBNAV: dict[str, tuple[Tab, ...]] = {
    "bestellingen": (
        Tab(_("Overzicht"), "orders:list", 10),
        # Wat er per post weg moet, met teller (productowner, 20 dec 2026).
        Tab(
            pgettext_lazy("tab", "Per post"),
            "orders:post",
            20,
            badge="sidebar_post_te_doen",
            alleen_als=_verstuurt_per_post,
        ),
        Tab(pgettext_lazy("tab", "Herhalingen"), "recurring-overview", 20),
        Tab(_("Mislukte pogingen"), "orders:mislukte_pogingen", 20),
        Tab(
            _("Pin niet bevestigd"),
            "orders:pin_niet_bevestigd",
            40,
            badge="sidebar_pin_unconfirmed",
        ),
    ),
    "leveringen": (
        Tab(_("Wachtrij"), "sourcing:pakbon_wachtrij_page", 30),
        Tab(_("Alle leveringen"), "sourcing:pakbon_leveringen_page", 30),
        Tab(_("Massabalans"), "sourcing:massabalans_page", 30, module="organic_admin_enabled"),
        Tab(
            pgettext_lazy("zijbalk", "Trace"),
            "sourcing:trace_page",
            30,
            module="organic_admin_enabled",
        ),
    ),
    "rapportage": (
        Tab(_("Overzicht"), "orders:reports", 40),
        Tab(_("Integriteit"), "orders:reports_integrity", 40),
        Tab(_("Uitbetalingen"), "orders:payout_uitbetalingen", 40),
        Tab(_("Boekhouding-controle"), "orders:boekhouding_controle", 40),
        Tab(_("Zonder boeking"), "orders:accounting_home_list", 40),
    ),
}


@dataclass(frozen=True)
class ZichtbareTab:
    label: Any
    href: str
    actief: bool
    badge: str


def subnav_voor(
    onderdeel: str, staff_level: int, match: ResolverMatch | None, tenant: Any
) -> tuple[ZichtbareTab, ...]:
    """De tabs van dit onderdeel voor dit rolniveau; leeg bij minder dan twee tabs."""
    huidig = ""
    if match is not None:
        huidig = (
            f"{match.namespace}:{match.url_name}" if match.namespace else (match.url_name or "")
        )
    tabs = tuple(
        ZichtbareTab(
            label=tab.label,
            href=reverse(tab.url_name),
            actief=huidig in (tab.url_name, *tab.url_names),
            badge=tab.badge,
        )
        for tab in SUBNAV[onderdeel]
        if staff_level >= tab.min_level
        and (not tab.module or getattr(tenant, tab.module, False))
        and (tab.alleen_als is None or tab.alleen_als(tenant))
    )
    return tabs if len(tabs) > 1 else ()
