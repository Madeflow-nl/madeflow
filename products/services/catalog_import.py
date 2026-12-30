"""Een leverancierscatalogus (JSON) idempotent omzetten in producten met varianten.

Eerste gebruik: het koffie-assortiment van BOOT voor een bakkerij (19 koffies, thee later
met dezelfde code). Per product een hoofdproduct met varianten (maling x
gewicht), een retailprijs incl. btw per variant, teksten, optioneel foto's, en
per variant de intentie "houdt voorraad" of een eigen levertijd.

Waarheids-contract:

- **Idempotent op SKU, per tenant.** Bestaat de SKU al in deze bakkerij, dan
  wordt dat product bijgewerkt; anders aangemaakt. Een SKU van een andere
  bakkerij wordt nooit geraakt (elke query is tenant-gescoped).
- **Alles of niets.** ``toepassen=True`` schrijft in een transactie; een fout
  halverwege laat nul producten achter. ``toepassen=False`` (dry-run) schrijft
  niets en geeft hetzelfde rapport.
- **Fail-closed.** Een ontbrekend verplicht veld, een onbekende btw-slug of een
  foto die geen afbeelding is: ``ValueError`` met een Nederlandse zin, niets
  geschreven.
- **Voorraad niet zonder telling.** ``houd_voorraad: true`` zet de vlag NIET:
  voorraad aanzetten vraagt een getelde beginstand (``zet_voorraad_stand``, via
  de backoffice). De import noteert per variant "voorraad later tellen".

JSON-contract (zie ``docs/features/catalogus-import.md``)::

    {"categorie": "Koffie", "producten": [
      {"sku": "BOOT-COL", "naam": "Colombia", "kort": "...", "lang": "...",
       "ingredienten": "100% arabica koffiebonen", "btw": "laag",
       "fotos": ["https://..."],
       "varianten": [
         {"sku": "BOOT-COL-B250", "naam": "Bonen 250 g", "gewicht_g": 250,
          "prijs_incl": "11.00", "houd_voorraad": true},
         {"sku": "BOOT-COL-E1000", "naam": "Gemalen espressopotje 1 kg",
          "gewicht_g": 1000, "prijs_incl": "42.50", "levertijd_dagen": 7}]}]}
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

import requests
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from django.utils.text import slugify
from PIL import Image, UnidentifiedImageError

from core.services.activity_log import log_activity
from pricing.utils import incl_to_excl
from products.models import PriceCategory, Product, ProductCategory, VatCategory
from products.services.bestelbaar import staat_los_in_afspraak
from products.services.pricing_write import set_product_price

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser

    from core.models import Tenant

FOTO_TIMEOUT_S = 10
FOTO_MAX_BYTES = 10 * 1024 * 1024
MAX_FOTOS = 2


class _DryRun(Exception):
    """Interne vlag: rol de transactie terug na een dry-run."""


@dataclass
class _Run:
    """Wat elke stap van een import nodig heeft, in een object."""

    tenant: Tenant
    retail: PriceCategory
    categorie: ProductCategory
    rapport: ImportRapport
    actor: AbstractBaseUser | None
    toepassen: bool
    # Bestanden die al in media staan: bij een fout halverwege weer weg, want
    # de transactie rolt alleen de database terug.
    bestanden: list[str] = field(default_factory=list)


@dataclass
class ImportRapport:
    """Wat de import deed (of zou doen), per SKU."""

    nieuw: list[str] = field(default_factory=list)
    gewijzigd: list[str] = field(default_factory=list)
    ongewijzigd: list[str] = field(default_factory=list)
    voorraad_later_tellen: list[str] = field(default_factory=list)
    toegepast: bool = False


def importeer_catalogus(
    tenant: Tenant,
    data: dict[str, Any],
    *,
    toepassen: bool,
    actor: AbstractBaseUser | None = None,
) -> ImportRapport:
    """Zet *data* om in producten van *tenant*; zie de module-docstring voor het contract.

    Dry-run en echte run lopen door exact hetzelfde pad; de dry-run rolt aan het
    eind de transactie terug. Zo toont de dry-run precies wat ``--apply`` doet.
    """
    rapport = ImportRapport()
    producten = _verplicht(data, "producten", "catalogus")
    if not isinstance(producten, list) or not producten:
        raise ValueError("De catalogus bevat geen producten.")
    bestanden: list[str] = []
    try:
        with transaction.atomic():
            run = _Run(
                tenant=tenant,
                retail=_retail_categorie(tenant),
                categorie=_categorie(tenant, str(_verplicht(data, "categorie", "catalogus"))),
                rapport=rapport,
                actor=actor,
                toepassen=toepassen,
                bestanden=bestanden,
            )
            for regel in producten:
                _importeer_product(run, regel)
            if not toepassen:
                raise _DryRun
    except _DryRun:
        return rapport
    except Exception:
        for naam in bestanden:
            default_storage.delete(naam)
        raise
    rapport.toegepast = True
    # Een samenvattende regel voor de hele import (per product logt _noteer al).
    log_activity(
        tenant=tenant,
        actor=actor,
        action="catalogus_import_toegepast",
        target_type="product",
        target_label=(
            f"Catalogus-import: {len(rapport.nieuw)} nieuw, {len(rapport.gewijzigd)} gewijzigd"
        ),
        changes={
            "nieuw": len(rapport.nieuw),
            "gewijzigd": len(rapport.gewijzigd),
            "ongewijzigd": len(rapport.ongewijzigd),
        },
    )
    return rapport


def _verplicht(regel: dict[str, Any], sleutel: str, waar: str) -> Any:
    """Waarde van *sleutel*, of een ValueError die zegt wat er mist en waar."""
    waarde = regel.get(sleutel)
    if waarde is None or waarde == "" or waarde == []:
        raise ValueError(f"Veld '{sleutel}' ontbreekt bij {waar}.")
    return waarde


def _categorie(tenant: Tenant, naam: str) -> ProductCategory:
    categorie, _ = ProductCategory.objects.get_or_create(
        tenant=tenant, slug=slugify(naam), defaults={"name": naam}
    )
    return categorie


def _retail_categorie(tenant: Tenant) -> PriceCategory:
    """De standaard-prijscategorie van de bakkerij; zonder die stoppen."""
    retail = PriceCategory.objects.for_tenant(tenant).filter(is_default=True).first()
    if retail is None:
        raise ValueError("Deze bakkerij heeft geen standaard-prijscategorie.")
    return retail  # type: ignore[no-any-return]


def _btw(tenant: Tenant, slug: str) -> VatCategory:
    btw: VatCategory | None = VatCategory.objects.filter(tenant=tenant, slug=slug).first()
    if btw is None:
        raise ValueError(f"Onbekende btw-categorie '{slug}'.")
    return btw


def _importeer_product(run: _Run, regel: dict[str, Any]) -> None:
    """Een hoofdproduct plus zijn varianten; teksten, btw en categorie op het hoofdproduct.

    Het hoofdproduct krijgt de prijs van de goedkoopste variant: webshop-lijst,
    categorie-tabs en de kassa-kiezer tonen alleen producten met een eigen prijs,
    en op de kaart is het de "vanaf"-prijs. Bestellen gaat altijd via een variant.
    """
    tenant = run.tenant
    sku = str(_verplicht(regel, "sku", "een product"))
    waar = f"product {sku}"
    velden = {
        "name": str(_verplicht(regel, "naam", waar)),
        "short_description": str(regel.get("kort", ""))[:160],
        "description": str(regel.get("lang", "")),
        "ingredients_text": str(regel.get("ingredienten", ""))[:500],
        "vat_category": _btw(tenant, str(_verplicht(regel, "btw", waar))),
        # Geen exclude_from_production: fysieke artikelen horen op het
        # productie-overzicht (klaarzetten per afhaaldag), en een tweede import
        # mag het vinkje dat de bakker zelf zette niet terugdraaien.
        # Alleen via een zak te bestellen: de prijs op het hoofdproduct is de
        # vanaf-prijs voor de kaart (products/services/bestelbaar.py).
        "alleen_via_varianten": True,
    }
    varianten = _verplicht(regel, "varianten", waar)
    vanaf = min(_prijs(v, f"variant {v.get('sku', '?')}") for v in varianten)
    bestaand = Product.objects.filter(tenant=tenant, sku=sku, alleen_via_varianten=False).first()
    if bestaand is not None and staat_los_in_afspraak(tenant, bestaand.pk):
        # Anders faalt die afspraak zodra het product alleen via een zak kan.
        raise ValueError(
            f"Product {sku} staat los in een vaste bestelling of extra; zet die eerst om."
        )
    hoofd, status = _schrijf(tenant, sku, velden, parent=None)
    if hoofd.houd_voorraad:
        # Vangnet, zelfde regel als de productformulier-voordeur: geen varianten
        # onder een product dat zelf voorraad houdt.
        raise ValueError(f"Product {sku} houdt zelf voorraad bij; zet die eerst uit.")
    hoofd.categories.add(run.categorie)
    gewijzigd = _zet_prijs(hoofd, run.retail, vanaf)
    fotos = regel.get("fotos") or []
    if fotos and not hoofd.image:
        _zet_fotos(run, hoofd, fotos, sku)
        gewijzigd = True
    if gewijzigd and status == "ongewijzigd":
        status = "gewijzigd"
    _noteer(run, sku, status, hoofd)
    for variant in varianten:
        _importeer_variant(run, variant, hoofd)


def _importeer_variant(run: _Run, regel: dict[str, Any], hoofd: Product) -> None:
    """Een variant: naam, gewicht, levertijd, prijs incl. btw, voorraad-intentie."""
    sku = str(_verplicht(regel, "sku", f"een variant van {hoofd.sku}"))
    waar = f"variant {sku}"
    naam = str(_verplicht(regel, "naam", waar))
    levertijd = regel.get("levertijd_dagen")
    velden = {
        "name": hoofd.name,
        "variant_name": naam,
        "weight_grams": regel.get("gewicht_g"),
        "min_order_cutoff_days": int(levertijd) if levertijd is not None else None,
        "vat_category": hoofd.vat_category,
    }
    variant, status = _schrijf(run.tenant, sku, velden, parent=hoofd)
    if _zet_prijs(variant, run.retail, _prijs(regel, waar)) and status == "ongewijzigd":
        status = "gewijzigd"
    _noteer(run, sku, status, variant)
    if regel.get("houd_voorraad") and not variant.houd_voorraad:
        run.rapport.voorraad_later_tellen.append(f"{hoofd.name} {naam} ({sku})")


def _prijs(regel: dict[str, Any], waar: str) -> Decimal:
    try:
        prijs = Decimal(str(_verplicht(regel, "prijs_incl", waar)))
    except InvalidOperation:
        raise ValueError(f"Prijs bij {waar} is geen bedrag.") from None
    if prijs <= 0:
        raise ValueError(f"Prijs bij {waar} moet hoger dan nul zijn.")
    return prijs


def _schrijf(
    tenant: Tenant, sku: str, velden: dict[str, Any], *, parent: Product | None
) -> tuple[Product, str]:
    """Maak of werk bij op SKU binnen deze tenant; geeft (product, status)."""
    from recipes.services.productgewicht import kies_hele_batches, zet_productgetallen

    bestaand = Product.objects.filter(tenant=tenant, sku=sku).first()
    if bestaand is None:
        getallen = {"weight_grams": velden.pop("weight_grams")} if "weight_grams" in velden else {}
        product = Product.objects.create(tenant=tenant, sku=sku, parent=parent, **velden)
        zet_productgetallen(product, **getallen)
        if parent is not None:
            kies_hele_batches(product)  # variant onder een ouder met recept (R14a)
        return product, "nieuw"
    if bestaand.parent_id != (parent.pk if parent else None):
        raise ValueError(f"SKU {sku} bestaat al, maar hoort bij een ander product.")
    anders = [naam for naam, waarde in velden.items() if getattr(bestaand, naam) != waarde]
    if "weight_grams" in anders:
        from recipes.services.productgewicht import volgt_receptversie

        if volgt_receptversie(bestaand) and velden["weight_grams"] is None:
            # Geen gewicht in de catalogus is geen wijziging: het gewicht komt uit het recept.
            anders.remove("weight_grams")
        elif volgt_receptversie(bestaand):
            raise ValueError(
                f"SKU {sku}: het gewicht volgt het recept; wijzig het in een proef van het recept."
            )
    for naam in anders:
        if naam != "weight_grams":
            setattr(bestaand, naam, velden[naam])
    if set(anders) - {"weight_grams"}:
        bestaand.save()
    if "weight_grams" in anders:
        zet_productgetallen(bestaand, weight_grams=velden["weight_grams"])
    return bestaand, "gewijzigd" if anders else "ongewijzigd"


def _zet_prijs(product: Product, retail: PriceCategory, prijs_incl: Decimal) -> bool:
    """Zet de retailprijs via de service-deur; True als er iets veranderde.

    Een prijsregel die de bakker op "niet actief" zette blijft uit: de import is
    een prijsupdate, geen heractivering (en de dry-run zou anders ONGEWIJZIGD
    melden terwijl de zak weer bestelbaar wordt). Toont de categorie prijzen
    excl. btw, dan rekent de import de incl-prijs zelf om; ``set_product_price``
    zou een incl-bedrag daar als excl opslaan.
    """
    bestaand = product.prices.filter(category=retail).values_list("price", "is_available").first()
    actief = bestaand[1] if bestaand is not None else True
    if retail.display_incl_vat:
        pp, _oud = set_product_price(product, retail, price_incl=prijs_incl, is_available=actief)
    else:
        tarief = product.vat_category.rate if product.vat_category else Decimal("0")
        excl = incl_to_excl(prijs_incl, tarief)
        pp, _oud = set_product_price(product, retail, price_excl=excl, is_available=actief)
    return bestaand is None or bestaand[0] != pp.price


def _noteer(run: _Run, sku: str, status: str, product: Product) -> None:
    getattr(run.rapport, status).append(sku)
    if status == "ongewijzigd":
        return
    log_activity(
        tenant=run.tenant,
        actor=run.actor,
        action=f"catalogus_import_{status}",
        target_type="product",
        target_id=product.pk,
        target_label=f"{product.name} {product.variant_name}".strip(),
    )


def _zet_fotos(run: _Run, product: Product, urls: list[Any], sku: str) -> None:
    """Hoofd- en tweede foto van URL's; alles wat geen afbeelding is: stoppen.

    De dry-run haalt en controleert de foto's wel (zodat een kapotte URL daar al
    opvalt), maar bewaart niets: een bestand in media rolt niet mee terug.
    """
    velden = ["image", "image_secondary"]
    inhoud = [_download_foto(str(url), sku) for url in urls[:MAX_FOTOS]]
    if not run.toepassen:
        return
    for index, bytes_ in enumerate(inhoud):
        naam = f"{slugify(product.name) or 'product'}-{index + 1}.png"
        veld = getattr(product, velden[index])
        veld.save(naam, ContentFile(bytes_), save=False)
        run.bestanden.append(veld.name)
    product.save()
    # Beeldverwerking na save() kan een nieuw (webp-)bestand opleveren.
    run.bestanden.extend(getattr(product, v).name for v in velden if getattr(product, v))


def _download_foto(url: str, sku: str) -> bytes:
    """Haal een foto op (alleen https, alleen image/*, max 10 MB) en zet hem op wit.

    Transparante PNG's worden hier op een witte ondergrond gezet: de gewone
    beeldverwerking maakt er RGB van, en dan wordt transparant zwart.
    """
    if urlparse(url).scheme != "https":
        raise ValueError(f"Foto bij {sku} moet een https-adres zijn.")
    try:
        antwoord = requests.get(url, timeout=FOTO_TIMEOUT_S)
    except requests.RequestException as err:
        raise ValueError(f"Foto bij {sku} kon niet worden opgehaald ({url}).") from err
    soort = antwoord.headers.get("Content-Type", "")
    if antwoord.status_code != 200 or not soort.startswith("image/"):
        raise ValueError(f"Foto bij {sku} is geen afbeelding ({url}).")
    if len(antwoord.content) > FOTO_MAX_BYTES:
        raise ValueError(f"Foto bij {sku} is groter dan 10 MB.")
    try:
        return _op_wit(antwoord.content)
    except (UnidentifiedImageError, OSError) as err:
        raise ValueError(f"Foto bij {sku} is geen leesbare afbeelding ({url}).") from err


def _op_wit(inhoud: bytes) -> bytes:
    """Zet een afbeelding met transparantie op wit; geeft PNG-bytes terug."""
    beeld: Image.Image = Image.open(io.BytesIO(inhoud))
    if beeld.mode in ("RGBA", "LA") or "transparency" in beeld.info:
        beeld = beeld.convert("RGBA")
        wit = Image.new("RGBA", beeld.size, (255, 255, 255, 255))
        beeld = Image.alpha_composite(wit, beeld)
    uit = io.BytesIO()
    beeld.convert("RGB").save(uit, format="PNG")
    return uit.getvalue()
