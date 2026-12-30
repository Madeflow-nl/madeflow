"""Markup van de kennispagina's (docs/features/winkelpaginas.md, "Kennispagina's").

Bloemtypen: een ``Article`` met de T-typen als ``DefinedTermSet`` (elk type met zijn Duitse en
Italiaanse naam) en de eigen producten als ``mentions``. Oogst: een ``Dataset`` met per meting
een ``PropertyValue`` met uitleg, zodat Google Dataset Search en AI-assistenten de cijfers met
bron en lab kunnen citeren. Uit dezelfde gegevens als de pagina.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.urls import reverse

from shop.seo import _safe_jsonld_dumps, organisatie_jsonld
from shop.seo_recept import auteur_jsonld
from shop.seo_winkel import kruimelpad_jsonld

if TYPE_CHECKING:
    from core.models import Tenant
    from shop.services.kennispagina import Bloemtypen, Oogst


def _graaf(data: dict[str, Any], kruimels: list[tuple[str, str]]) -> str:
    return _safe_jsonld_dumps(
        {"@context": "https://schema.org", "@graph": [data, kruimelpad_jsonld(kruimels)]}
    )


def bloemtypen_jsonld(
    pagina: Bloemtypen,
    *,
    url: str,
    titel: str,
    tenant: Tenant,
    kruimels: list[tuple[str, str]],
    basis: str,
) -> str:
    termen = [
        {
            "@type": "DefinedTerm",
            "name": r.frans,
            "alternateName": [f"{r.duits} (Duitsland)", f"tipo {r.italiaans} (Italië)"],
            "description": r.omschrijving,
        }
        for r in pagina.rijen
    ]
    data: dict[str, Any] = {
        "@type": "Article",
        "@id": f"{url}#artikel",
        "headline": titel,
        "url": url,
        "mainEntityOfPage": url,
        "inLanguage": "nl",
        "author": auteur_jsonld(tenant),
        "publisher": organisatie_jsonld(tenant),
        "about": {
            "@type": "DefinedTermSet",
            "name": "Bloemtypen naar asgehalte",
            "hasDefinedTerm": termen,
        },
        "mentions": [
            {
                "@type": "Product",
                "name": p.name,
                "url": f"{basis}{reverse('shop-winkel-product', args=[p.slug])}",
            }
            for p in pagina.producten
        ],
    }
    gewijzigd = max((p.updated_at for p in pagina.producten), default=None)
    if gewijzigd:
        data["dateModified"] = gewijzigd.date().isoformat()
    return _graaf(data, kruimels)


def oogst_jsonld(
    pagina: Oogst,
    *,
    url: str,
    titel: str,
    beschrijving: str,
    tenant: Tenant,
    kruimels: list[tuple[str, str]],
) -> str:
    uitleg = {u["sleutel"].lower(): u["tekst"] for u in pagina.uitleg}
    variabelen: dict[str, dict[str, Any]] = {}
    for meting in pagina.metingen:
        for w in meting.waarden:
            sleutel = w["sleutel"]
            if sleutel.lower() not in variabelen:
                variabele: dict[str, Any] = {"@type": "PropertyValue", "name": sleutel}
                if w["eenheid"]:
                    variabele["unitText"] = w["eenheid"]
                if sleutel.lower() in uitleg:
                    variabele["description"] = uitleg[sleutel.lower()]
                variabelen[sleutel.lower()] = variabele
    labs = sorted({m.analyse.lab for m in pagina.metingen if m.analyse.lab})
    data: dict[str, Any] = {
        "@type": "Dataset",
        "@id": f"{url}#metingen",
        "name": titel,
        "description": beschrijving,
        "url": url,
        "inLanguage": "nl",
        "creator": auteur_jsonld(tenant),
        "publisher": organisatie_jsonld(tenant),
        "temporalCoverage": str(pagina.jaar),
        "isAccessibleForFree": True,
        "variableMeasured": list(variabelen.values()),
    }
    if labs:
        data["measurementTechnique"] = labs
    if pagina.laatste:
        data["dateModified"] = pagina.laatste.isoformat()
    return _graaf(data, kruimels)


def watertemperatuur_jsonld(
    *, url: str, titel: str, tenant: Tenant, kruimels: list[tuple[str, str]]
) -> str:
    """De rekenhulp als gratis ``WebApplication`` plus de methode als ``HowTo``."""
    app: dict[str, Any] = {
        "@type": "WebApplication",
        "@id": f"{url}#rekenhulp",
        "name": titel,
        "url": url,
        "applicationCategory": "UtilitiesApplication",
        "operatingSystem": "Alle browsers",
        "isAccessibleForFree": True,
        "inLanguage": "nl",
        "author": auteur_jsonld(tenant),
        "publisher": organisatie_jsonld(tenant),
    }
    stappen = [
        ("Meet het meel", "Steek een thermometer in de zak meel of bloem."),
        ("Meet de ruimte", "Meet de temperatuur van de keuken waar je kneedt."),
        (
            "Kies de deegtemperatuur",
            "24 °C is goed voor desembrood: gist en melkzuurbacteriën werken dan in balans.",
        ),
        (
            "Reken het water uit",
            "Water = 3 × deegtemperatuur − meel − ruimte − wrijving. Wrijving is de warmte van "
            "het kneden: met de hand ongeveer 2 °C, met een machine ongeveer 12 °C. Een desem "
            "of voordeeg tel je mee: + (deegtemperatuur − desem) × zijn aandeel op het meel.",
        ),
        (
            "Meet en stel bij",
            "Meet het deeg na het kneden. Wijkt het af, reken dan je eigen wrijving uit: "
            "3 × gemeten deeg − meel − ruimte − water.",
        ),
    ]
    howto = {
        "@type": "HowTo",
        "@id": f"{url}#methode",
        "name": "De watertemperatuur voor je deeg bepalen",
        "inLanguage": "nl",
        "tool": [{"@type": "HowToTool", "name": "thermometer"}],
        "step": [
            {"@type": "HowToStep", "position": i, "name": naam, "text": tekst}
            for i, (naam, tekst) in enumerate(stappen, start=1)
        ],
    }
    return _safe_jsonld_dumps(
        {"@context": "https://schema.org", "@graph": [app, howto, kruimelpad_jsonld(kruimels)]}
    )


def bloemkiezer_jsonld(
    *,
    url: str,
    titel: str,
    tenant: Tenant,
    kruimels: list[tuple[str, str]],
    keuzes: list[tuple[str, str]],
) -> str:
    """Het overzicht als ``ItemList`` van de keuzepagina's (naam, adres)."""
    data = {
        "@type": "ItemList",
        "@id": f"{url}#keuzes",
        "name": titel,
        "itemListElement": [
            {"@type": "ListItem", "position": i, "name": naam, "url": adres}
            for i, (naam, adres) in enumerate(keuzes, start=1)
        ],
    }
    return _graaf(data, kruimels)


def bloemadvies_jsonld(
    *,
    url: str,
    vraag: str,
    advies: str,
    tenant: Tenant,
    kruimels: list[tuple[str, str]],
    producten: list[tuple[str, str]],
) -> str:
    """Een keuzepagina als ``Article`` met de vraag als kop en de producten als ``mentions``."""
    data: dict[str, Any] = {
        "@type": "Article",
        "@id": f"{url}#advies",
        "headline": vraag,
        "description": advies,
        "url": url,
        "mainEntityOfPage": url,
        "inLanguage": "nl",
        "author": auteur_jsonld(tenant),
        "publisher": organisatie_jsonld(tenant),
        "mentions": [{"@type": "Product", "name": n, "url": a} for n, a in producten],
    }
    return _graaf(data, kruimels)


_SOORT_TYPE = {
    "natuurwinkel": "Store",
    "winkel": "Store",
    "horeca": "FoodEstablishment",
    "boerderij": "LocalBusiness",
}


def verkooppunten_jsonld(
    punten: list[Any], *, url: str, titel: str, kruimels: list[tuple[str, str]]
) -> str:
    """De verkooppunten als ``ItemList`` van zaken met plaats en eigen website."""
    items = []
    for i, punt in enumerate(punten, start=1):
        v = punt.verkooppunt
        zaak: dict[str, Any] = {
            "@type": _SOORT_TYPE.get(v.soort, "LocalBusiness"),
            "name": v.naam,
            "address": {
                "@type": "PostalAddress",
                "addressLocality": v.plaats,
                "addressCountry": "NL",
            },
        }
        if v.website:
            zaak["url"] = v.website
        items.append({"@type": "ListItem", "position": i, "item": zaak})
    data = {
        "@type": "ItemList",
        "@id": f"{url}#verkooppunten",
        "name": titel,
        "itemListElement": items,
    }
    return _graaf(data, kruimels)


def _vraag_entiteit(vraag: str, antwoord: str, url: str) -> dict[str, Any]:
    return {
        "@type": "Question",
        "name": vraag,
        "url": url,
        "acceptedAnswer": {"@type": "Answer", "text": antwoord, "url": url},
    }


def vragen_jsonld(
    *,
    url: str,
    tenant: Tenant,
    kruimels: list[tuple[str, str]],
    vragen: list[tuple[str, str, str]],
) -> str:
    """Het overzicht als ``FAQPage``: elke vraag met antwoord en het adres van de eigen pagina."""
    data: dict[str, Any] = {
        "@type": "FAQPage",
        "@id": f"{url}#vragen",
        "url": url,
        "inLanguage": "nl",
        "author": auteur_jsonld(tenant),
        "mainEntity": [_vraag_entiteit(v, a, u) for v, a, u in vragen],
    }
    return _graaf(data, kruimels)


def vraag_jsonld(
    *,
    url: str,
    vraag: str,
    antwoord: str,
    tenant: Tenant,
    kruimels: list[tuple[str, str]],
    producten: list[tuple[str, str]],
) -> str:
    """Eén vraagpagina als ``FAQPage`` met één vraag; de producten als ``mentions``."""
    data: dict[str, Any] = {
        "@type": "FAQPage",
        "@id": f"{url}#vraag",
        "url": url,
        "inLanguage": "nl",
        "author": auteur_jsonld(tenant),
        "publisher": organisatie_jsonld(tenant),
        "mainEntity": [_vraag_entiteit(vraag, antwoord, url)],
        "mentions": [{"@type": "Product", "name": n, "url": a} for n, a in producten],
    }
    return _graaf(data, kruimels)


def artikel_jsonld(
    *,
    url: str,
    titel: str,
    beschrijving: str,
    tekst: str,
    tenant: Tenant,
    kruimels: list[tuple[str, str]],
    gepubliceerd: str,
    gewijzigd: str,
) -> str:
    """Een artikel van de bakker als ``Article`` met de hele tekst als ``articleBody``."""
    data: dict[str, Any] = {
        "@type": "Article",
        "@id": f"{url}#artikel",
        "headline": titel,
        "description": beschrijving,
        "articleBody": tekst,
        "url": url,
        "mainEntityOfPage": url,
        "inLanguage": "nl",
        "author": auteur_jsonld(tenant),
        "publisher": organisatie_jsonld(tenant),
        "datePublished": gepubliceerd,
        "dateModified": gewijzigd,
    }
    return _graaf(data, kruimels)
