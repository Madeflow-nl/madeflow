"""Eén maker voor de getoonde naam- en taalsnapshot van een orderregel (COMMIT_48).

Bouwt `OrderLine.text_snapshot` uit de server-side productcontext in de ordertaal, nooit uit
tekst die de browser meestuurt. Productnaam en variantnaam zijn eigennamen en blijven
letterlijk Nederlands (2026-11-08 "1a"); optienamen komen uit de bulkleeskern met
NL-terugval. Geeft de browser mee welke taal en vertaalversie hij liet zien, dan moet dat
gelijk zijn aan wat de server nu zou tonen; anders weigert de maker (`shown_text_changed`),
zodat de checkout opnieuw kan tonen in plaats van een naam stil te vervangen (COMMIT_49C001).
Schrijft niets; de regelwriter (COMMIT_50) slaat het resultaat op.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from core.language_policy import normalize_language
from core.models import Tenant
from core.translation_content import canonical_text, object_source_hash
from orders.models.language_snapshot import TextSnapshotError, validate_text_snapshot
from products.models import Product, ProductOption
from products.services.translated_content import product_texts


@dataclass(frozen=True)
class ShownVersion:
    """Wat de browser zegt te hebben getoond: alleen taal en versie, nooit tekst."""

    language: str
    version: int | None


def _letterlijk(kind: str, veld: str, text: str) -> dict[str, Any]:
    """Eigennaam: NL-bron zonder vertaalversie, met een hash van de getoonde tekst."""
    canoniek = canonical_text(text, "plain")
    digest = hashlib.sha256(f"{kind}.{veld}\n{canoniek}".encode()).hexdigest()
    return {"text": canoniek, "language": "nl", "source_hash": digest, "version": None}


def _check_scope(tenant: Tenant, product: Product, options: Sequence[ProductOption]) -> None:
    if product.tenant_id != tenant.pk:
        raise TextSnapshotError("tenant_mismatch")
    from products.services.keuzes import horen_bij

    if not horen_bij(product, options):
        raise TextSnapshotError("option_mismatch")


def build_line_text_snapshot(
    *,
    tenant: Tenant,
    order_language: str,
    product: Product,
    options: Sequence[ProductOption] = (),
    shown_options: Mapping[int, ShownVersion] | None = None,
) -> dict[str, Any]:
    """Snapshot voor één regel; fail-closed bij vreemde tenant, taal of gewijzigde tekst.

    Waarheids-contract: de productnaam (bij een variant die van het hoofdproduct) en de
    variantnaam (ook zonder hoofdproduct) blijven letterlijk; een optie krijgt de geldige vertaling in de ordertaal of
    de actuele NL-tekst. Met `shown_options` moet per optie de getoonde taal en versie gelijk
    zijn aan de huidige; een ontbrekende of afwijkende opgave weigert. Latere bronwijzigingen
    raken een eenmaal gemaakte snapshot niet: die is een losse kopie.
    """
    # audit: geen gebruikersactie - bouwt alleen een snapshot, schrijft niets.
    language = normalize_language(order_language)
    if language is None:
        raise TextSnapshotError("unsupported_language")
    _check_scope(tenant, product, options)
    basis = product.parent if product.parent is not None else product
    snapshot: dict[str, Any] = {"product": _letterlijk("product", "name", basis.name)}
    # Variantnaam ook zonder hoofdproduct: zo toonde de factuur hem altijd ("Brood (Groot)",
    # besluit 2026-11-09 "2a"). Bij een variant zonder variantnaam de eigen naam.
    if product.parent_id or product.variant_name:
        snapshot["variant"] = _letterlijk(
            "product", "variant_name", product.variant_name or product.name
        )
    texts = product_texts(tenant=tenant, language=language, options=options).options
    entries = []
    for option in options:
        resolved = texts[(option.pk, "name")]
        version = None if resolved.language == "nl" else resolved.translation_version
        if shown_options is not None:
            if shown_options.get(option.pk) != ShownVersion(resolved.language, version):
                raise TextSnapshotError("shown_text_changed")
        entries.append(
            {
                "text": resolved.text,
                "language": resolved.language,
                "source_hash": object_source_hash(option, "option", "name"),
                "version": version,
            }
        )
    snapshot["options"] = entries
    validate_text_snapshot(snapshot)
    return snapshot
