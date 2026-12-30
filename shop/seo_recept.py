"""``Recipe``-markup voor de winkelpagina van een recept (docs/features/winkelpaginas.md, "Recepten").

Uit dezelfde ``Receptweergave`` als de zichtbare pagina, zodat markup en pagina hetzelfde zeggen:
naam, foto, auteur (de bakker uit ``Tenant.winkelpaginas_auteur``, anders de bakkerij), datums,
opbrengst, categorie, tijden, gereedschap, trefwoorden, alle ingrediënten en per sectie een
``HowToSection`` met stappen die elk een naam en een eigen anker op de pagina hebben. Een recept
is gratis en krijgt daarom geen ``Product`` met ``Offer``. Geen keuken, voedingswaarde of
beoordeling: die staan niet in de receptinhoud en worden niet verzonnen.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from shop.seo import _safe_jsonld_dumps, organisatie_jsonld
from shop.seo_winkel import kruimelpad_jsonld

if TYPE_CHECKING:
    from core.models import Tenant
    from products.models import Product
    from shop.services.receptpagina import Deel, Receptweergave


def _tekst(stap: dict[str, Any]) -> str:
    """De tekst van een stap; bij de tijdlijn met de ingrediënten ervoor."""
    ingredienten = ", ".join(i.tekst for i in stap.get("ingredienten", []))
    delen = [f"{ingredienten}." if ingredienten else "", stap.get("tekst", "")]
    if stap.get("keuze"):
        delen.insert(0, f"{stap['keuze'][:1].upper()}{stap['keuze'][1:]}.")
    tekst = " ".join(d for d in delen if d).strip()
    return tekst or str(stap["naam"])


def _stappen(deel: Deel, url: str) -> list[dict[str, Any]]:
    return [
        {
            "@type": "HowToStep",
            "name": stap["naam"],
            "text": _tekst(stap),
            "url": f"{url}#{stap['anker']}",
        }
        for stap in deel.stappen
    ]


def auteur_jsonld(tenant: Tenant) -> dict[str, Any]:
    """De bakker als ``Person`` ("Jan de Vries, bakker"), anders de bakkerij."""
    bakkerij = organisatie_jsonld(tenant)
    if not tenant.winkelpaginas_auteur:
        return bakkerij
    naam, _, functie = tenant.winkelpaginas_auteur.partition(",")
    persoon: dict[str, Any] = {"@type": "Person", "name": naam.strip(), "worksFor": bakkerij}
    if functie.strip():
        persoon["jobTitle"] = functie.strip()
    return persoon


def recept_jsonld(
    recept: Product,
    weergave: Receptweergave,
    *,
    url: str,
    beeld: str,
    tenant: Tenant,
    kruimels: list[tuple[str, str]],
) -> str:
    """De volledige JSON-LD voor de pagina van een recept als veilige string."""
    data: dict[str, Any] = {
        "@type": "Recipe",
        "@id": f"{url}#recept",
        "name": weergave.titel,
        "url": url,
        "mainEntityOfPage": url,
        "inLanguage": "nl",
        "author": auteur_jsonld(tenant),
        "publisher": organisatie_jsonld(tenant),
        "datePublished": recept.created_at.date().isoformat(),
        "dateModified": recept.updated_at.date().isoformat(),
        "recipeIngredient": weergave.ingredienten,
        "recipeInstructions": [
            {
                "@type": "HowToSection",
                # Een deel zonder kop (de tijdlijn bovenaan "desem opstarten") krijgt de naam
                # van het recept: Google wil bij elke sectie een naam (Search Console, 19 nov).
                "name": d.titel or d.kop or weergave.titel,
                "itemListElement": _stappen(d, url),
            }
            for d in weergave.delen
            if d.stappen
        ],
    }
    duur = f"Recept voor thuis, {weergave.duur}." if weergave.duur else ""
    beschrijving = " ".join(t for t in (weergave.ondertitel, duur) if t)
    if beschrijving:
        data["description"] = beschrijving
    if weergave.kenmerken:
        data["recipeYield"] = [weergave.kenmerken[0]["waarde"], weergave.opbrengst]
    if weergave.categorie:
        data["recipeCategory"] = weergave.categorie
    if weergave.tijden.get("bakken"):
        data["cookTime"] = weergave.tijden["bakken"]
    if weergave.tijden.get("totaal"):
        data["totalTime"] = weergave.tijden["totaal"]
    if weergave.gereedschap:
        data["tool"] = [{"@type": "HowToTool", "name": g} for g in weergave.gereedschap]
    if weergave.trefwoorden:
        data["keywords"] = ", ".join(weergave.trefwoorden)
    if beeld:
        data["image"] = [beeld]
    return _safe_jsonld_dumps(
        {"@context": "https://schema.org", "@graph": [data, kruimelpad_jsonld(kruimels)]}
    )
