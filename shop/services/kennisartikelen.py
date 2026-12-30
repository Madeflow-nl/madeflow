"""Artikelen in de kennisrubriek: verhalen van de bakker (docs/features/winkelpaginas.md, "Artikelen").

Elk gepubliceerd ``KennisArtikel`` is een eigen pagina onder ``/winkel/kennis/<slug>/``. De tekst
is platte tekst: een witregel begint een nieuwe alinea, een regel met ``## `` is een tussenkop.
Knoppen onderaan wijzen alleen naar paden op dezelfde site. Vastleggen via
``zet_kennisartikel`` (het vulcommando ``vul_kennisartikelen``): een bestaande slug wordt
bijgewerkt, zodat dezelfde lijst opnieuw ingelezen kan worden zonder dubbele artikelen.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils.text import slugify

from shop.models import KennisArtikel, KennisVraag
from shop.services.indexnow import meld_pad
from shop.services.productpagina import NietGevonden

if TYPE_CHECKING:
    from core.models import Tenant

# Vaste kennispagina's onder /winkel/kennis/: een artikel mag hun adres niet innemen.
GERESERVEERD = frozenset({"bloemtypen", "watertemperatuur", "vragen"})
_OOGST = re.compile(r"oogst-\d+")
ONDERWERPEN = dict(KennisVraag.ONDERWERPEN)


class KennisartikelFout(ValueError):
    """Een artikel dat niet vastgelegd kan worden (gereserveerde slug, lege tekst, vreemde link)."""


@dataclass(frozen=True)
class Blok:
    kop: bool
    tekst: str


@dataclass(frozen=True)
class Artikelpagina:
    artikel: KennisArtikel
    blokken: list[Blok]
    knoppen: list[dict[str, str]]


def blokken(tekst: str) -> list[Blok]:
    """De tekst in tussenkoppen en alinea's; enkele regeleinden in een alinea worden spaties."""
    uit: list[Blok] = []
    for stuk in tekst.replace("\r\n", "\n").split("\n\n"):
        regels = [r.strip() for r in stuk.split("\n") if r.strip()]
        alinea: list[str] = []
        for regel in regels:
            if regel.startswith("## "):
                if alinea:
                    uit.append(Blok(False, " ".join(alinea)))
                    alinea = []
                uit.append(Blok(True, regel[3:].strip()))
            else:
                alinea.append(regel)
        if alinea:
            uit.append(Blok(False, " ".join(alinea)))
    return uit


def _gepubliceerd(tenant: Tenant) -> list[KennisArtikel]:
    if not tenant.winkelpaginas_aan:
        raise NietGevonden
    return list(KennisArtikel.objects.for_tenant(tenant).filter(gepubliceerd=True))


def artikelpagina(tenant: Tenant, slug: str) -> Artikelpagina:
    """Eén gepubliceerd artikel in blokken; NietGevonden als het er niet (live) is."""
    artikel = next((a for a in _gepubliceerd(tenant) if a.slug == slug), None)
    if artikel is None:
        raise NietGevonden
    return Artikelpagina(artikel, blokken(artikel.tekst), schone_knoppen(artikel.knoppen))


def artikelen_over(tenant: Tenant, onderwerp: str) -> list[KennisArtikel]:
    """Gepubliceerde artikelen over dit onderwerp, voor de links vanaf andere kennispagina's."""
    if not tenant.winkelpaginas_aan:
        return []
    return list(
        KennisArtikel.objects.for_tenant(tenant).filter(gepubliceerd=True, onderwerp=onderwerp)
    )


def slugs_in_sitemap(tenant: Tenant) -> list[str]:
    """De slugs van de gepubliceerde artikelen; leeg als de winkelpagina's uit staan."""
    if not tenant.winkelpaginas_aan:
        return []
    return list(
        KennisArtikel.objects.for_tenant(tenant)
        .filter(gepubliceerd=True)
        .values_list("slug", flat=True)
    )


def _intern(url: str) -> bool:
    return url.startswith("/") and not url.startswith("//") and "\\" not in url


def schone_knoppen(knoppen: Any) -> list[dict[str, str]]:
    """Alleen knoppen met tekst en een intern pad; de rest valt weg (fail-closed bij tonen)."""
    if not isinstance(knoppen, list):
        return []
    uit = []
    for k in knoppen:
        if not isinstance(k, dict):
            continue
        tekst, url = str(k.get("tekst", "")).strip(), str(k.get("url", "")).strip()
        if tekst and _intern(url):
            uit.append({"tekst": tekst, "url": url})
    return uit


def _controleer(slug: str, titel: str, beschrijving: str, tekst: str, onderwerp: str) -> None:
    if slug in GERESERVEERD or _OOGST.fullmatch(slug):
        raise KennisartikelFout(f"Het adres {slug!r} is van een vaste kennispagina.")
    if not titel or not tekst or not beschrijving:
        raise KennisartikelFout("Titel, beschrijving en tekst mogen niet leeg zijn.")
    if len(beschrijving) > 160:
        raise KennisartikelFout(f"Beschrijving van {slug} is langer dan 160 tekens.")
    if onderwerp and onderwerp not in ONDERWERPEN:
        raise KennisartikelFout(f"Onbekend onderwerp {onderwerp!r}.")


@transaction.atomic
def zet_kennisartikel(
    tenant: Tenant,
    *,
    titel: str,
    beschrijving: str,
    tekst: str,
    slug: str = "",
    onderwerp: str = "",
    knoppen: list[dict[str, str]] | None = None,
    volgorde: int = 0,
    gepubliceerd: bool = False,
) -> KennisArtikel:
    """Leg een artikel vast of werk het bij (op slug); knoppen alleen naar eigen paden."""
    # audit: geen gebruikersactie - aangeroepen vanuit het vulcommando, dat zelf logt
    titel, beschrijving, tekst = titel.strip(), beschrijving.strip(), tekst.strip()
    slug = slug or slugify(titel)[:120]
    _controleer(slug, titel, beschrijving, tekst, onderwerp)
    gevraagd = knoppen or []
    schoon = schone_knoppen(gevraagd)
    if len(schoon) != len(gevraagd):
        raise KennisartikelFout(f"Knoppen van {slug} moeten tekst en een pad als /winkel/ hebben.")
    artikel, _ = KennisArtikel.objects.update_or_create(
        tenant=tenant,
        slug=slug,
        defaults={
            "titel": titel,
            "beschrijving": beschrijving,
            "tekst": tekst,
            "onderwerp": onderwerp,
            "knoppen": schoon,
            "volgorde": volgorde,
            "gepubliceerd": gepubliceerd,
        },
    )
    if gepubliceerd:
        meld_pad(tenant, "shop-winkel-kennis-artikel", [slug])
    return artikel
