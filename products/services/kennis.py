"""Productkennis lezen en schrijven (docs/features/winkelpaginas.md, "Productkennis").

Eén bron voor pagina, markup en feed: ``kenmerken_voor`` geeft de kenmerken in vaste
volgorde. ``zet_kenmerken`` vervangt ze in één transactie; lege waarden vallen weg en een
dubbele sleutel wordt geweigerd.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from products.kennis_sjablonen import sjabloon_voor
from products.models import Kenmerk, Product, ProductVraag

MAX_KENMERKEN = 30
MAX_VRAGEN = 15


def kenmerken_voor(product: Product) -> list[dict[str, str]]:
    """De kenmerken van een product als lijst van {"sleutel", "waarde"}."""
    return [{"sleutel": k.sleutel, "waarde": k.waarde} for k in product.kenmerken.all()]


def lege_sjabloonrijen(product: Product) -> list[dict[str, str]]:
    """Sjabloonsleutels die het product nog niet heeft, als lege rijen voor het formulier."""
    namen = list(product.categories.values_list("name", flat=True)) if product.pk else []
    aanwezig = set(product.kenmerken.values_list("sleutel", flat=True)) if product.pk else set()
    return [{"sleutel": s, "waarde": ""} for s in sjabloon_voor(namen) if s not in aanwezig]


def schoon_kenmerken(rijen: list[dict[str, str]]) -> list[tuple[str, str]]:
    """Controleer en normaliseer invoer; lege waarden vallen weg. Geen databasewerk."""
    schoon: list[tuple[str, str]] = []
    gezien: set[str] = set()
    for rij in rijen:
        sleutel = str(rij.get("sleutel", "")).strip()[:60]
        waarde = str(rij.get("waarde", "")).strip()[:200]
        if not sleutel or not waarde:
            continue
        if sleutel.lower() in gezien:
            raise ValidationError(
                {
                    "kenmerken": _("Het kenmerk '%(sleutel)s' staat er twee keer in.")
                    % {"sleutel": sleutel}
                }
            )
        gezien.add(sleutel.lower())
        schoon.append((sleutel, waarde))
    if len(schoon) > MAX_KENMERKEN:
        raise ValidationError(
            {"kenmerken": _("Maximaal %(max)s kenmerken.") % {"max": MAX_KENMERKEN}}
        )
    return schoon


def zet_kenmerken(product: Product, rijen: list[dict[str, str]]) -> list[Kenmerk]:
    """Vervang de kenmerken van ``product`` door ``rijen`` (volgorde = lijstvolgorde)."""
    # audit: geen gebruikersactie - onderdeel van het opslaan van een product; dat wordt al gelogd
    schoon = schoon_kenmerken(rijen)
    with transaction.atomic():
        product.kenmerken.all().delete()
        return Kenmerk.objects.bulk_create(
            Kenmerk(product=product, sleutel=s, waarde=w, volgorde=i)
            for i, (s, w) in enumerate(schoon)
        )


def vragen_voor(product: Product) -> list[dict[str, str]]:
    """De vragen met antwoord van een product, in volgorde."""
    return [{"vraag": v.vraag, "antwoord": v.antwoord} for v in product.vragen.all()]


def zet_vragen(product: Product, rijen: list[dict[str, str]]) -> list[ProductVraag]:
    """Vervang de vragen van ``product``; regels zonder vraag of antwoord vallen weg."""
    # audit: geen gebruikersactie - onderdeel van het opslaan van een product; dat wordt al gelogd
    schoon = [
        (str(r.get("vraag", "")).strip()[:200], str(r.get("antwoord", "")).strip()[:1500])
        for r in rijen
    ]
    schoon = [(v, a) for v, a in schoon if v and a]
    if len(schoon) > MAX_VRAGEN:
        raise ValidationError({"vragen": f"Maximaal {MAX_VRAGEN} vragen."})
    with transaction.atomic():
        product.vragen.all().delete()
        return ProductVraag.objects.bulk_create(
            ProductVraag(product=product, vraag=v, antwoord=a, volgorde=i)
            for i, (v, a) in enumerate(schoon)
        )
