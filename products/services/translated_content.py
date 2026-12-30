"""Product-, categorie- en optieteksten in bulk uitlezen (COMMIT_41).

Dunne wrapper op `core/services/translated_content.py`: per meegegeven modelsoort
hoogstens één query. Varianttekst is de optienaam. Allergenen, prijs en voorraad komen
altijd van het product zelf en worden hier nooit vervangen of leeggemaakt.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from core.models import Tenant
from core.services.translated_content import ResolvedText, resolve_translations
from products.models import (
    Product,
    ProductCategory,
    ProductCategoryTranslation,
    ProductOption,
    ProductOptionTranslation,
    ProductTranslation,
)

Texts = dict[tuple[int, str], ResolvedText]


@dataclass(frozen=True)
class ProductTexts:
    products: Texts = field(default_factory=dict)
    categories: Texts = field(default_factory=dict)
    options: Texts = field(default_factory=dict)


def product_texts(
    *,
    tenant: Tenant,
    language: str,
    products: Sequence[Product] = (),
    categories: Sequence[ProductCategory] = (),
    options: Sequence[ProductOption] = (),
) -> ProductTexts:
    """Teksten per (id, veld) in `language` met expliciete NL-terugval; zie `resolve_translations`."""
    return ProductTexts(
        products=resolve_translations(
            tenant=tenant,
            language=language,
            kind="product",
            sources=products,
            translation_model=ProductTranslation,
            relation="product",
        ),
        categories=resolve_translations(
            tenant=tenant,
            language=language,
            kind="category",
            sources=categories,
            translation_model=ProductCategoryTranslation,
            relation="category",
        ),
        options=resolve_translations(
            tenant=tenant,
            language=language,
            kind="option",
            sources=options,
            translation_model=ProductOptionTranslation,
            relation="option",
        ),
    )


def toon_vertaald(
    *,
    tenant: Tenant,
    language: str,
    products: Sequence[Product] = (),
    categories: Sequence[ProductCategory] = (),
) -> None:
    """Zet geldige vertalingen in het geheugen op de instanties, alleen voor weergave.

    Voor server-gerenderde winkelpagina's (COMMIT_42C001): templates, meta en JSON-LD
    lezen dan vanzelf de vertaalde tekst. Per instantie komt in `nl_terugval` welke
    getoonde velden Nederlands blijven, zodat de template `lang="nl"` kan zetten. Een
    instantie met vertaalde weergave weigert `save()`; ze wordt nooit teruggeschreven.
    """
    texts = product_texts(
        tenant=tenant, language=language, products=products, categories=categories
    )
    for group, sources in ((texts.products, products), (texts.categories, categories)):
        for source in sources:
            terugval = set()
            for (pk, name), resolved in group.items():
                if pk != source.pk:
                    continue
                if resolved.fallback:
                    terugval.add(name)
                elif resolved.language != "nl":
                    setattr(source, name, resolved.text)
                    source._vertaalde_weergave = True  # type: ignore[union-attr]
            # Lege korte uitleg toont de ingekorte lange: dan telt de taal van de lange.
            if not getattr(source, "short_description", "x") and "description" in terugval:
                terugval.add("short_description")
            source.nl_terugval = frozenset(terugval)  # type: ignore[union-attr]
