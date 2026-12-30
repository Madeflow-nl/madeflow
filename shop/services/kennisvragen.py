"""Vraagpagina's: vakvragen met het antwoord van de bakker (docs/features/winkelpaginas.md).

Elke gepubliceerde ``KennisVraag`` is een eigen pagina, met een overzicht per onderwerp. De
producten bij een vraag zijn alleen de zichtbare producten van dezelfde bakkerij. Vastleggen gaat
via ``zet_kennisvraag`` (het vulcommando ``vul_kennisvragen``): een bestaande slug wordt
bijgewerkt, zodat na elke workshop dezelfde lijst opnieuw ingelezen kan worden.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils.text import slugify

from products.models import Product
from shop.models import KennisVraag
from shop.services.indexnow import meld_pad
from shop.services.productpagina import NietGevonden
from shop.services.winkeloverzicht import zichtbare_producten

if TYPE_CHECKING:
    from core.models import Tenant

ONDERWERP_NAMEN = dict(KennisVraag.ONDERWERPEN)


class KennisvraagFout(ValueError):
    """Een vraag die niet vastgelegd kan worden (onbekend onderwerp of product)."""


@dataclass(frozen=True)
class Onderwerp:
    sleutel: str
    naam: str
    vragen: list[KennisVraag]


@dataclass(frozen=True)
class Vraagpagina:
    vraag: KennisVraag
    alineas: list[str]
    producten: list[Product]
    verwant: list[KennisVraag]


def alineas(antwoord: str) -> list[str]:
    """Het antwoord in alinea's: een witregel begint een nieuwe, enkele regeleinden worden spaties."""
    return [" ".join(blok.split()) for blok in antwoord.split("\n\n") if blok.strip()]


def _gepubliceerd(tenant: Tenant) -> list[KennisVraag]:
    if not tenant.winkelpaginas_aan:
        raise NietGevonden
    return list(KennisVraag.objects.for_tenant(tenant).filter(gepubliceerd=True))


def vragen_per_onderwerp(tenant: Tenant) -> list[Onderwerp]:
    """Alle gepubliceerde vragen, gegroepeerd in de vaste volgorde van de onderwerpen."""
    vragen = _gepubliceerd(tenant)
    if not vragen:
        raise NietGevonden
    return [
        Onderwerp(sleutel, naam, [v for v in vragen if v.onderwerp == sleutel])
        for sleutel, naam in KennisVraag.ONDERWERPEN
        if any(v.onderwerp == sleutel for v in vragen)
    ]


def vraagpagina(tenant: Tenant, slug: str) -> Vraagpagina:
    """Eén gepubliceerde vraag met zichtbare producten en andere vragen over hetzelfde onderwerp."""
    vragen = _gepubliceerd(tenant)
    vraag = next((v for v in vragen if v.slug == slug), None)
    if vraag is None:
        raise NietGevonden
    producten = list(
        zichtbare_producten(tenant)
        .filter(pk__in=vraag.producten.values_list("pk", flat=True))
        .order_by("name")
    )
    verwant = [v for v in vragen if v.onderwerp == vraag.onderwerp and v.pk != vraag.pk][:5]
    return Vraagpagina(vraag, alineas(vraag.antwoord), producten, verwant)


def slugs_in_sitemap(tenant: Tenant) -> list[str]:
    """De slugs van de gepubliceerde vragen; leeg als de winkelpagina's uit staan."""
    if not tenant.winkelpaginas_aan:
        return []
    return list(
        KennisVraag.objects.for_tenant(tenant)
        .filter(gepubliceerd=True)
        .values_list("slug", flat=True)
    )


@transaction.atomic
def zet_kennisvraag(
    tenant: Tenant,
    *,
    vraag: str,
    antwoord: str,
    onderwerp: str,
    slug: str = "",
    product_slugs: list[str] | None = None,
    bron: str = "",
    volgorde: int = 0,
    gepubliceerd: bool = False,
) -> KennisVraag:
    """Leg een vraag vast of werk hem bij (op slug); producten moeten van deze bakkerij zijn."""
    # audit: geen gebruikersactie - aangeroepen vanuit het vulcommando, dat zelf logt
    if onderwerp not in ONDERWERP_NAMEN:
        raise KennisvraagFout(f"Onbekend onderwerp {onderwerp!r}.")
    vraag, antwoord = vraag.strip(), antwoord.strip()
    if not vraag or not antwoord:
        raise KennisvraagFout("Vraag en antwoord mogen niet leeg zijn.")
    slug = slug or slugify(vraag)[:120]
    gevraagd = list(dict.fromkeys(product_slugs or []))
    producten = list(Product.objects.filter(tenant=tenant, slug__in=gevraagd, parent__isnull=True))
    onbekend = sorted(set(gevraagd) - {p.slug for p in producten})
    if onbekend:
        raise KennisvraagFout(f"Onbekende producten voor {slug}: {', '.join(onbekend)}.")
    item, _ = KennisVraag.objects.update_or_create(
        tenant=tenant,
        slug=slug,
        defaults={
            "vraag": vraag,
            "antwoord": antwoord,
            "onderwerp": onderwerp,
            "bron": bron,
            "volgorde": volgorde,
            "gepubliceerd": gepubliceerd,
        },
    )
    item.producten.set(producten)
    if gepubliceerd:
        meld_pad(tenant, "shop-winkel-kennis-vraag", [slug])
    return item
