"""Zoekbalk bovenin de backoffice: één zoekopdracht over alles (PLAN_BACKOFFICE_OPRUIMEN COMMIT_21).

Per domein een kleine functie die de bestaande, per bakkerij afgeschermde querysets gebruikt.
Wie wat mag zien volgt hetzelfde rolniveau als de zijbalk en de pagina's zelf; de view eist
daarnaast inloggen. Rangorde binnen een groep: exacte treffer, dan begin, dan ergens erin.
Hooguit vijf treffers per groep, een vast aantal queries.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from django.db.models import Q
from django.urls import reverse
from django.utils.formats import date_format
from django.utils.translation import gettext

from core.navigatie import SUBNAV, Tab, alle_paginas, item_zichtbaar
from core.phone import normalize_phone, telefoon_cijfers
from core.settings_index import index_voor
from customers.models import Customer
from orders.models import Order
from orders.services.order_zoeken import filter_op_zoekterm
from products.models import Product

if TYPE_CHECKING:
    from core.models import Tenant

MAX_PER_GROEP = 5
MIN_TEKENS = 2


@dataclass(frozen=True)
class Treffer:
    titel: str
    sub: str
    href: str


@dataclass
class Groep:
    label: str
    treffers: list[Treffer] = field(default_factory=list)


def _rang(titel: str, tekst: str) -> int:
    titel, tekst = titel.lower(), tekst.lower()
    if titel == tekst:
        return 0
    if titel.startswith(tekst):
        return 1
    return 2


def _bestellingen(tenant: Tenant, tekst: str) -> list[Treffer]:
    qs = filter_op_zoekterm(Order.objects.for_tenant(tenant), tekst).select_related("customer")
    orders = list(qs.order_by("-pickup_date", "-pk")[:20])
    orders.sort(key=lambda o: _rang(o.order_number or "", tekst))
    treffers = []
    for order in orders[:MAX_PER_GROEP]:
        klant = order.customer.name if order.customer else (order.billing_name or "")
        datum = order.fulfilment_date
        sub = " · ".join(x for x in (klant, date_format(datum, "D j M") if datum else "") if x)
        treffers.append(
            Treffer(
                order.order_number or str(order.pk), sub, reverse("orders:detail", args=[order.pk])
            )
        )
    return treffers


def _klanten(tenant: Tenant, tekst: str) -> list[Treffer]:
    voorwaarde = (
        Q(name__icontains=tekst)
        | Q(email__icontains=tekst)
        | Q(company_name__icontains=tekst)
        | Q(phone__icontains=tekst)
    )
    qs = Customer.objects.for_tenant(tenant).filter(is_system=False, is_archived=False)
    cijfers = normalize_phone(tekst)
    if len(cijfers) >= 3:
        qs = qs.annotate(_zoek_tel=telefoon_cijfers("phone"))
        voorwaarde |= Q(_zoek_tel__contains=cijfers)
    klanten = list(qs.filter(voorwaarde).order_by("name")[:20])
    klanten.sort(key=lambda k: _rang(k.name or "", tekst))
    return [
        Treffer(k.name or k.email, k.email or "", reverse("customers:detail", args=[k.pk]))
        for k in klanten[:MAX_PER_GROEP]
    ]


def _producten(tenant: Tenant, tekst: str) -> list[Treffer]:
    qs = (
        Product.objects.for_tenant(tenant)
        .filter(is_archived=False)
        .filter(Q(name__icontains=tekst) | Q(sku__icontains=tekst))
    )
    producten = list(qs.order_by("name")[:20])
    producten.sort(key=lambda p: _rang(p.name or "", tekst))
    return [
        Treffer(p.name, p.sku or "", reverse("products:edit", args=[p.pk]))
        for p in producten[:MAX_PER_GROEP]
    ]


def _bevat(tekst: str, *velden: str) -> bool:
    woorden = tekst.lower().split()
    inhoud = " ".join(velden).lower()
    return all(w in inhoud for w in woorden)


def _instellingen(tenant: Tenant, tekst: str, superuser: bool) -> list[Treffer]:
    treffers = [
        Treffer(r["titel"], r["pad"], r["href"])
        for r in index_voor(tenant, superuser=superuser)
        if _bevat(tekst, r["titel"], r["pad"])
    ]
    return treffers[:MAX_PER_GROEP]


def _tab_zichtbaar(tab: Tab, tenant: Tenant, staff_level: int) -> bool:
    return staff_level >= tab.min_level and (not tab.module or getattr(tenant, tab.module, False))


def _paginas(tenant: Tenant, tekst: str, staff_level: int) -> list[Treffer]:
    paginas = [
        Treffer(str(item.label), "", reverse(item.url_name))
        for item in alle_paginas()
        if item_zichtbaar(item, staff_level, tenant) and _bevat(tekst, str(item.label))
    ]
    gezien = {t.href for t in paginas}
    for tab in (tab for tabs in SUBNAV.values() for tab in tabs):
        href = reverse(tab.url_name)
        if href in gezien or not _tab_zichtbaar(tab, tenant, staff_level):
            continue
        if _bevat(tekst, str(tab.label)):
            paginas.append(Treffer(str(tab.label), "", href))
            gezien.add(href)
    return paginas[:MAX_PER_GROEP]


def zoek(tenant: Tenant, tekst: str, *, staff_level: int, superuser: bool = False) -> list[Groep]:
    """Gegroepeerde treffers voor dit rolniveau; leeg onder twee tekens."""
    tekst = (tekst or "").strip()
    if len(tekst) < MIN_TEKENS:
        return []
    groepen: list[Groep] = []
    if staff_level >= 10:
        groepen.append(Groep(gettext("Bestellingen"), _bestellingen(tenant, tekst)))
    if staff_level >= 20:
        groepen.append(Groep(gettext("Klanten"), _klanten(tenant, tekst)))
    if staff_level >= 30:
        groepen.append(Groep(gettext("Producten"), _producten(tenant, tekst)))
    if staff_level >= 40:
        groepen.append(Groep(gettext("Instellingen"), _instellingen(tenant, tekst, superuser)))
    groepen.append(Groep(gettext("Pagina's"), _paginas(tenant, tekst, staff_level)))
    return [g for g in groepen if g.treffers]
