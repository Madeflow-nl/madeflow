"""Sterren-blok voor de dagelijkse mail-digest.

`build_rating_digest(window_start)` vat de productbeoordelingen (de sterren uit
de review-mail aan vaste klanten) van één bakkerij bij elkaar: aantal, gemiddelde,
verdeling per sterrental en de negatieve beoordelingen met hun feedbacktekst.

Bewust één bakkerij (`settings.DIGEST_RATINGS_TENANT_SLUG`) en niet alle live
tenants: de feedbacktekst is klantinhoud, en die hoort alleen in de digest voor
de eigen bakkerij van de platform-eigenaar. 1 query, onafhankelijk van het
aantal beoordelingen.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from django.conf import settings

from core.constants import BEOORDELING_KLACHT_TOT_STERREN
from products.models import ProductRating

# Tot en met dit sterrental telt een beoordeling als negatief. Eén bron met de
# dankpagina en de klant-tijdlijn: `core.constants.BEOORDELING_KLACHT_TOT_STERREN`.
NEGATIVE_MAX_STARS = BEOORDELING_KLACHT_TOT_STERREN

FEEDBACK_MAX_CHARS = 200


@dataclass(frozen=True)
class NegativeRating:
    """Eén negatieve beoordeling, zoals hij in de digest komt."""

    stars: int
    product_name: str
    feedback: str


@dataclass
class RatingDigest:
    """Samenvatting van de beoordelingen van één bakkerij in het venster."""

    tenant_slug: str
    count: int = 0
    average: float = 0.0
    # Sterrental -> aantal, alleen sterrentallen die voorkomen, hoogste eerst.
    distribution: list[tuple[int, int]] = field(default_factory=list)
    negatives: list[NegativeRating] = field(default_factory=list)

    @property
    def distribution_label(self) -> str:
        """Verdeling als één regel tekst, bv. "5★ 2x, 4★ 1x".

        In Python en niet in het template: djLint breekt een for-loop over regels
        en dan komen er losse spaties rond de komma's in de mail.
        """
        return ", ".join(f"{stars}★ {n}x" for stars, n in self.distribution)


def _shorten(text: str) -> str:
    text = " ".join(text.split())
    if len(text) <= FEEDBACK_MAX_CHARS:
        return text
    return text[: FEEDBACK_MAX_CHARS - 3].rstrip() + "..."


def build_rating_digest(window_start: datetime) -> RatingDigest | None:
    """Vat de beoordelingen van de digest-bakkerij sinds ``window_start`` samen.

    Contract: zonder ingestelde slug geen blok (None). Met slug altijd een
    RatingDigest, ook bij nul beoordelingen, zodat een lege dag zichtbaar is en
    niet te verwarren met een kapot blok. Precies 1 query.
    """
    slug = settings.DIGEST_RATINGS_TENANT_SLUG
    if not slug:
        return None

    ratings = list(
        # tenant-unscoped: operator-digest, gefilterd op 1 vaste bakkerij via de order
        ProductRating.objects.filter(order__tenant__slug=slug, created_at__gte=window_start)
        .select_related("product")
        .order_by("created_at")
    )
    digest = RatingDigest(tenant_slug=slug, count=len(ratings))
    if not ratings:
        return digest

    digest.average = round(sum(r.stars for r in ratings) / len(ratings), 1)
    per_stars: dict[int, int] = {}
    for rating in ratings:
        per_stars[rating.stars] = per_stars.get(rating.stars, 0) + 1
    digest.distribution = sorted(per_stars.items(), reverse=True)
    digest.negatives = [
        NegativeRating(stars=r.stars, product_name=r.product.name, feedback=_shorten(r.feedback))
        for r in ratings
        if r.stars <= NEGATIVE_MAX_STARS
    ]
    return digest
