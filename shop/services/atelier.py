"""Bouwstenen achter de website-stekkerdoos (shop/services/site.py).

Kaartregels, sterren uit de reviewmail, de volgende bakdag en de volgorde van recensies; plus
de tekstdelen met accent (``*langzaam*``) die de sjabloonfilters in ``site_tags`` gebruiken.
Een ontwerp leest dit nooit direct, alleen via ``site_gegevens``. Alles request-vrij en
tenant-gescoped.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.db.models import Avg, Count
from django.urls import reverse
from django.utils import timezone
from django.utils.text import Truncator

from core.models import Tenant
from products.models import Product
from shop.services.homepage_service import (
    winkel_producten,
    zet_weergaveprijzen,
)
from shop.services.productpagina import MIN_BEOORDELINGEN

MAX_KAARTREGELS = 12


@dataclass(frozen=True)
class Deel:
    """Een stuk tekst, met of zonder accent."""

    tekst: str
    accent: bool = False


@dataclass(frozen=True)
class Sterren:
    """Gemiddelde en aantal beoordelingen uit de reviewmail."""

    gemiddelde: Decimal
    aantal: int


@dataclass
class Kaartregel:
    product: Product
    naam: str
    sub: str
    noot: str
    noot_nl: bool
    categorie: str
    url: str
    sterren: Sterren | None = None


def accent_delen(tekst: str) -> list[Deel]:
    """``"We bakken *langzaam*"`` wordt ``[Deel("We bakken "), Deel("langzaam", True)]``.

    Een oneven aantal sterretjes laat het laatste stuk gewoon staan: liever een sterretje te
    weinig accent dan een halve zin in de accentkleur.
    """
    stukken = tekst.split("*")
    if len(stukken) % 2 == 0:
        laatste = stukken.pop()
        stukken[-1] = stukken[-1] + "*" + laatste
    return [Deel(s, accent=i % 2 == 1) for i, s in enumerate(stukken) if s]


def woorden(tekst: str) -> list[list[Deel]]:
    """De stelling per woord, voor het oplichten woord voor woord.

    Een woord kan uit meer delen bestaan: in ``*langzaam*,`` horen het accent en de komma bij
    elkaar, anders komt er een spatie voor de komma.
    """
    uit: list[list[Deel]] = []
    plakt = False  # het vorige deel eindigde midden in een woord
    for deel in accent_delen(tekst):
        stukken = deel.tekst.split()
        if not stukken:
            plakt = False
            continue
        eerste, *rest = stukken
        if plakt and uit and not deel.tekst[0].isspace():
            uit[-1].append(Deel(eerste, deel.accent))
        else:
            uit.append([Deel(eerste, deel.accent)])
        uit.extend([Deel(w, deel.accent)] for w in rest)
        plakt = not deel.tekst[-1].isspace()
    return uit


def volgende_bakdag(tenant: Tenant) -> tuple[date, datetime] | None:
    """Eerstvolgende afhaaldag met het moment waarop de bestelling ervoor sluit.

    Precies de datums die een gast in de webshop ziet: dezelfde helper als de checkout bij
    "alle locaties" (``_pickup_dates_and_blocked``: unie van open dagen, beschikbaarheidsperiodes,
    extra open dagen, sluitdagen en volle dagen) met de besteltijd van de standaard-prijscategorie
    (``get_effective_cutoff`` zonder account, zoals voor een gast). De sluittijd is de besteltijd
    op de laatste dag dat die afhaaldag nog kan (``order_cutoff_days`` ervoor); zonder besteltijd
    middernacht aan het eind van die dag. Geen afhaaldag binnen twee weken: ``None``.
    """
    from api.views.webshop_dates import _pickup_dates_and_blocked
    from orders.models import PickupLocation
    from pricing.services import get_effective_cutoff
    from products.models import PriceCategory

    if not PickupLocation.objects.for_tenant(tenant).filter(is_active=True).exists():
        return None
    standaard = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
    cutoff = get_effective_cutoff(tenant, standaard, None)
    datums, _blocked, _vol, _extra = _pickup_dates_and_blocked(tenant, None, None, cutoff)
    grens = timezone.localdate() + timedelta(days=14)
    datums = [d for d in datums if d <= grens]
    if not datums:
        return None
    bakdag = datums[0]
    laatste_besteldag = bakdag - timedelta(days=cutoff.order_cutoff_days)
    if cutoff.cutoff_time is None:
        sluit = datetime.combine(laatste_besteldag + timedelta(days=1), time.min)
    else:
        sluit = datetime.combine(laatste_besteldag, cutoff.cutoff_time)
    return bakdag, timezone.make_aware(sluit)


def _sterren(gem: Any, aantal: int) -> Sterren | None:
    if not aantal or aantal < MIN_BEOORDELINGEN:
        return None
    gemiddelde = Decimal(str(gem)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return Sterren(gemiddelde, aantal)


def sterren_per_product(product_ids: list[int]) -> dict[int, Sterren]:
    """Sterren per product uit de reviewmail, in één query; zelfde drempel als de productpagina.

    Alleen het getal, nooit de feedbacktekst: die schreef de klant aan de bakker.
    """
    from products.models import ProductRating

    rijen = (
        ProductRating.objects.filter(product_id__in=product_ids)
        .values("product_id")
        .annotate(gem=Avg("stars"), n=Count("id"))
    )
    uit = {}
    for rij in rijen:
        sterren = _sterren(rij["gem"], rij["n"])
        if sterren:
            uit[rij["product_id"]] = sterren
    return uit


def winkel_url() -> str:
    """Het pad van het assortiment, ook buiten een verzoek (shell, taak, later een API).

    Altijd uit de winkel-urlconf: binnen een verzoek kan de actieve urlconf de backoffice of de
    website op het hoofddomein zijn, en buiten een verzoek is het ``ROOT_URLCONF``. Het pad is in
    ``shop.urls`` en ``shop.urls_website`` hetzelfde (ADR-0026, regel 1).
    """
    return reverse("shop-products", urlconf="shop.urls")


def kaartregels(tenant: Tenant, language: str | None = None) -> list[Kaartregel]:
    """De kaart: wat de bakker uitlicht (de selectie van deze week), anders het assortiment.

    Dezelfde zichtbaarheidsregel als de rest van de homepage (``winkel_producten``). Alleen
    producten met een foto: Atelier is een fotokaart en een lege tegel maakt hem goedkoop.
    Een website zonder bestelknop is een menukaart: dan mag ook een alleen-kassa-product
    uitgelicht staan (een coupe die je aan tafel bestelt).
    """
    basis, standaard = winkel_producten(tenant, met_kassa=tenant.website_zonder_bestelknop)
    if standaard is None:
        return []
    basis = basis.exclude(image="").exclude(image__isnull=True)
    uitgelicht = basis.filter(is_featured=True)
    qs = uitgelicht if uitgelicht.exists() else basis
    producten = list(qs.prefetch_related("categories").order_by("name")[:MAX_KAARTREGELS])
    zet_weergaveprijzen(producten, standaard)
    if language:
        # Zelfde vertaling als de uitgelichte producten op de klassieke homepage.
        from products.services.translated_content import toon_vertaald

        toon_vertaald(tenant=tenant, language=language, products=producten)
    winkel = winkel_url()
    sterren = sterren_per_product([p.pk for p in producten])
    regels = []
    for p in producten:
        categorieen = list(p.categories.all())
        # "Frans grijs – Pain de campagne": de kop is het eerste deel, de rest staat eronder.
        naam, _, sub = p.name.partition(" – ")
        regels.append(
            Kaartregel(
                product=p,
                naam=naam.strip(),
                sub=sub.strip(),
                noot=Truncator(p.effective_short_description or "").words(14),
                noot_nl="short_description" in getattr(p, "nl_terugval", ()),
                categorie=categorieen[0].name if categorieen else "",
                url=f"{winkel}?product={p.pk}",
                sterren=sterren.get(p.pk),
            )
        )
    return regels


def recensies_op_volgorde(reviews: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Recensies met tekst eerst, daarbinnen de volgorde van Google; alleen sterren daarna."""
    return [r for r in reviews if r.get("text")] + [r for r in reviews if not r.get("text")]
