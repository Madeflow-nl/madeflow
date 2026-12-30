"""De juiste pdf van een digitaal product voor een taal (COMMIT_87, docs/features/meertaligheid.md).

Leest alleen. Een variant in de gevraagde taal wint; anders de hoofd-pdf met haar echte taal
(`Product.download_taal`, leeg = onbekend). Er wordt niets vertaald of geraden.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.db.models.fields.files import FieldFile

from core.language_policy import normalize_language
from core.models import Tenant
from products.models import Product, ProductDownloadVariant


@dataclass(frozen=True)
class GekozenDownload:
    """Het bestand dat de klant krijgt en de taal waarin het werkelijk is ("" = onbekend)."""

    bestand: FieldFile
    taal: str


def kies_download(product: Product, language: str) -> GekozenDownload | None:
    """Variant in `language`, anders de hoofd-pdf; None zonder pdf.

    Fail-closed: een onbekende taal geeft een fout; alleen varianten van de tenant van het
    product tellen.
    """
    # audit: geen gebruikersactie - leest alleen.
    taal = normalize_language(language)
    if taal is None:
        raise ValueError("unsupported_language")
    if taal != "nl":
        variant = (
            ProductDownloadVariant.objects.for_tenant(product.tenant)
            .filter(product=product, language=taal)
            .exclude(bestand="")
            .first()
        )
        if variant is not None:
            return GekozenDownload(variant.bestand, taal)
    if not product.download_bestand:
        return None
    return GekozenDownload(product.download_bestand, product.download_taal)


def ontbrekende_downloads(tenant: Tenant, language: str) -> list[int]:
    """Actieve digitale producten zonder pdf in `language`: blokkeert de taakgereedheid.

    Een hoofd-pdf telt alleen als haar taal bewezen gelijk is; onbekend telt nooit.
    """
    # audit: geen gebruikersactie - leest alleen.
    taal = normalize_language(language)
    if taal is None:
        raise ValueError("unsupported_language")
    producten = (
        Product.objects.for_tenant(tenant)
        .filter(is_active=True, is_digitaal=True)
        .exclude(download_bestand="")
        .order_by("pk")
    )
    met_variant = set(
        ProductDownloadVariant.objects.for_tenant(tenant)
        .filter(language=taal)
        .exclude(bestand="")
        .values_list("product_id", flat=True)
    )
    return [
        product.pk
        for product in producten
        if product.download_taal != taal and product.pk not in met_variant
    ]
