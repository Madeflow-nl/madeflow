"""FAQ, vaste winkelteksten en openingstijden in de taal van de bezoeker (COMMIT_44).

Dunne adapters op `core/services/translated_content.py`: per soort hoogstens één query, nul
in het Nederlands, alleen vertalingen van deze tenant en alleen als hun bronhash nog bij de
actuele NL-tekst hoort. Sluitings-, lever- en openingslogica blijven ongemoeid; dit leest
alleen tekst.
"""

from __future__ import annotations

from collections.abc import Sequence

from core.models import Tenant
from core.services.translated_content import (
    ResolvedText,
    resolve_translations,
    toon_op_instantie,
)
from orders.models import PickupLocation, PickupLocationTranslation
from shop.models import FaqItem, FaqItemTranslation, TenantTextTranslation

Texts = dict[tuple[int, str], ResolvedText]


def faq_teksten(*, tenant: Tenant, language: str, items: Sequence[FaqItem]) -> Texts:
    """Vraag en antwoord per FAQ-item, met NL-terugval."""
    # audit: geen gebruikersactie - leest alleen.
    return resolve_translations(
        tenant=tenant,
        language=language,
        kind="faq",
        sources=items,
        translation_model=FaqItemTranslation,
        relation="faq_item",
    )


def winkelteksten(*, tenant: Tenant, language: str) -> dict[str, ResolvedText]:
    """De vaste winkelteksten van deze tenant (voorwaarden, privacy, cookies, bezorgen)."""
    # audit: geen gebruikersactie - leest alleen.
    texts = resolve_translations(
        tenant=tenant,
        language=language,
        kind="tenant",
        sources=[tenant],
        translation_model=TenantTextTranslation,
        relation="tenant",
    )
    return {veld: resolved for (_, veld), resolved in texts.items()}


def openingstijden(*, tenant: Tenant, language: str, locations: Sequence[PickupLocation]) -> Texts:
    """Vrije openingstijdentekst per ophaallocatie (2026-11-08 "1a")."""
    # audit: geen gebruikersactie - leest alleen.
    return resolve_translations(
        tenant=tenant,
        language=language,
        kind="pickup_location",
        sources=locations,
        translation_model=PickupLocationTranslation,
        relation="location",
    )


def toon_vertaalde_instructies(
    *,
    tenant: Tenant,
    language: str,
    faq_items: Sequence[FaqItem] = (),
    locations: Sequence[PickupLocation] = (),
) -> None:
    """FAQ-items en vrije openingstijden in het geheugen vertalen, alleen voor weergave.

    Voor homepage, footer en themablokken (COMMIT_44C001); zie `toon_op_instantie`. Een
    rooster blijft het rooster; alleen de vrije tekst wordt vervangen.
    """
    faq = faq_teksten(tenant=tenant, language=language, items=faq_items)
    for item in faq_items:
        toon_op_instantie(faq, "faq", item)
    hours = openingstijden(tenant=tenant, language=language, locations=locations)
    for location in locations:
        toon_op_instantie(hours, "pickup_location", location)
