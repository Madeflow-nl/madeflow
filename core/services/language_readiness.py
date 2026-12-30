"""Gereedheidscheck voor het talenpakket EN/DE/FR (COMMIT_94, docs/features/meertaligheid.md).

Leest alleen en roept niets op afstand aan. Het pakket is pas gereed als er nul gaten zijn
over alle drie de talen samen; één ontbrekend stuk in één taal houdt ze alle drie uit.
Fail-closed: ontbrekend of verouderd bewijs is een gat, nooit een aanname. De check
beoordeelt niets zelf: dekking en taalbeoordeling komen uit een vastgelegd bewijsmanifest
dat bij de actuele releaseversie moet horen. Activeren gebeurt hier nooit (zie COMMIT_95).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.models import Tenant
from core.services.translated_content import resolve_translations

PACK_LANGUAGES = ("en", "de", "fr")
# Protocolversies die de huidige code verwacht; ouder bewijs blokkeert de vrijgave.
WORKER_PROTOCOL = "communication_context_v1"  # C66-C78: mail rendert in vastgelegde taal
DISPLAY_PROTOCOL = "shown_options_v1"  # C49C001/C49C002: getoonde versie verplicht
_ID = re.compile(r"[KMCDG]\d{2}")


@dataclass(frozen=True)
class ReadinessGap:
    """Eén reden waarom het pakket niet vrij mag; `code` is stabiel."""

    code: str
    language: str = ""
    detail: str = ""


@dataclass(frozen=True)
class ReadinessReport:
    tenant: str
    release_version: str
    gaps: tuple[ReadinessGap, ...] = field(default_factory=tuple)

    @property
    def ready(self) -> bool:
        """Alleen gereed zonder enig gat; dan gaan EN, DE en FR samen, anders geen van drieën."""
        return not self.gaps

    def lines(self) -> list[str]:
        """Droge rapportage zonder klantdata of teksten."""
        head = "GEREED (droog)" if self.ready else f"NIET GEREED: {len(self.gaps)} gaten"
        rows = [f"{head} tenant={self.tenant} release={self.release_version}"]
        rows += [f"- {g.code} {g.language} {g.detail}".rstrip() for g in self.gaps]
        return rows


def coverage_ids(dekking: Path) -> list[str]:
    """Alle rij-ID's uit i18n/dekking_rijen.json, in volgorde.

    Fail-closed: een ontbrekend, leeg of ongeldig bestand gooit `ValueError` (ook `OSError`
    is er een), zodat de check nooit met nul rijen als "alles gedekt" doorgaat.
    """
    data = json.loads(dekking.read_text(encoding="utf-8"))
    rows = data.get("rijen") if isinstance(data, dict) else None
    if (
        not isinstance(rows, list)
        or not rows
        or not all(isinstance(row, str) and _ID.fullmatch(row) for row in rows)
        or len(set(rows)) != len(rows)
    ):
        raise ValueError("dekking_ongeldig")
    return rows


def _evidence_gaps(
    evidence: dict[str, Any] | None, rows: Iterable[str], release_version: str
) -> list[ReadinessGap]:
    if not isinstance(evidence, dict):
        return [ReadinessGap("evidence_missing")]
    gaps = []
    if evidence.get("release_version") != release_version:
        gaps.append(ReadinessGap("evidence_stale", detail="release_version"))
    if evidence.get("worker_protocol") != WORKER_PROTOCOL:
        gaps.append(ReadinessGap("worker_protocol_stale"))
    if evidence.get("display_protocol") != DISPLAY_PROTOCOL:
        gaps.append(ReadinessGap("display_protocol_stale"))
    coverage = evidence.get("coverage") or {}
    for row in rows:
        if coverage.get(row) != "gereed":
            gaps.append(ReadinessGap("coverage_open", detail=row))
    reviews = evidence.get("reviews") or {}
    for language in PACK_LANGUAGES:
        review = reviews.get(language) or {}
        if not str(review.get("reviewer") or "").strip():
            gaps.append(ReadinessGap("review_missing", language))
        elif review.get("release_version") != release_version:
            gaps.append(ReadinessGap("review_stale", language))
    return gaps


def _content_sources(tenant: Tenant) -> list[tuple[str, Any, Any, str]]:
    """(soort, bronnen, vertaalmodel, relatie) voor alle actieve eigen inhoud."""
    from branding.models import BrandKit, BrandKitTranslation
    from pages.models import (
        Page,
        PageSection,
        PageSectionItem,
        PageSectionItemTranslation,
        PageSectionTranslation,
        PageTranslation,
    )
    from products.models import (
        Product,
        ProductCategory,
        ProductCategoryTranslation,
        ProductOption,
        ProductOptionTranslation,
        ProductTranslation,
    )

    pages = Page.objects.for_tenant(tenant).filter(is_active=True)
    sections = PageSection.objects.for_tenant(tenant).filter(page__in=pages, is_active=True)
    products = Product.objects.for_tenant(tenant).filter(is_active=True)
    return [
        ("product", products, ProductTranslation, "product"),
        (
            "category",
            ProductCategory.objects.for_tenant(tenant),
            ProductCategoryTranslation,
            "category",
        ),
        (
            "option",
            # Keuzes in lijsten aan actieve producten, ook gedeelde (ADR-0025).
            ProductOption.objects.filter(
                lijst__tenant=tenant, lijst__koppelingen__product__in=products
            ).distinct(),
            ProductOptionTranslation,
            "option",
        ),
        ("page", pages, PageTranslation, "page"),
        ("page_section", sections, PageSectionTranslation, "section"),
        (
            "page_section_item",
            PageSectionItem.objects.for_tenant(tenant).filter(section__in=sections),
            PageSectionItemTranslation,
            "item",
        ),
        ("brandkit", BrandKit.objects.filter(tenant=tenant), BrandKitTranslation, "brandkit"),
    ]


def content_gaps(tenant: Tenant, language: str) -> list[ReadinessGap]:
    """Gevulde NL-inhoud van deze tenant zonder actuele vertaling in `language`."""
    from products.services.download_language import ontbrekende_downloads
    from shop.translation_models import missing_shop_translations

    gaps = []
    for kind, sources, model, relation in _content_sources(tenant):
        texts = resolve_translations(
            tenant=tenant,
            language=language,
            kind=kind,
            sources=list(sources),
            translation_model=model,
            relation=relation,
        )
        gaps += [
            ReadinessGap("content_missing", language, f"{kind}:{pk}.{veld}")
            for (pk, veld), resolved in texts.items()
            if resolved.fallback
        ]
    gaps += [
        ReadinessGap("content_missing", language, f"{kind}:{pk}.{veld}")
        for kind, veld, pk in missing_shop_translations(tenant, language)
    ]
    gaps += [
        ReadinessGap("download_missing", language, f"product:{pk}")
        for pk in ontbrekende_downloads(tenant, language)
    ]
    return gaps


def check_language_readiness(
    *,
    tenant: Tenant,
    release_version: str,
    evidence: dict[str, Any] | None,
    dekking: Path,
    catalog_check: Callable[[], object],
) -> ReadinessReport:
    """Beoordeel het hele pakket droog; schrijft en activeert nooit iets.

    Waarheids-contract: gereed alleen als catalogi, dekking, taalbeoordeling, protocollen
    en alle eigen inhoud voor EN, DE en FR samen in orde zijn. `catalog_check` gooit bij
    een lege, fuzzy of placeholderfout (scripts.i18n_check.check_catalogs).
    """
    # audit: geen gebruikersactie - leest alleen; vrijgeven is COMMIT_95.
    if not release_version.strip():
        raise ValueError("release_version_missing")
    map_gaps = []
    try:
        rows = coverage_ids(dekking)
    except (OSError, ValueError) as exc:
        # Zonder leesbare dekkingskaart is niets bewezen: een eigen gat, nooit gereed.
        rows = []
        map_gaps.append(ReadinessGap("coverage_map_invalid", detail=type(exc).__name__))
    gaps = map_gaps + _evidence_gaps(evidence, rows, release_version)
    try:
        catalog_check()
    except Exception as exc:  # noqa: BLE001 - elke fout is een gat, nooit een vrijgave
        gaps.append(ReadinessGap("catalog_invalid", detail=type(exc).__name__))
    for language in PACK_LANGUAGES:
        gaps += content_gaps(tenant, language)
    return ReadinessReport(tenant=tenant.slug, release_version=release_version, gaps=tuple(gaps))


def load_evidence(path: Path) -> dict[str, Any] | None:
    """Lees het bewijsmanifest; ontbrekend of onleesbaar is geen bewijs."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None
