"""Vertaalde FAQ en vaste winkelteksten (COMMIT_34, docs/features/meertaligheid.md).

FAQ-vertalingen hangen aan `FaqItem`; vaste winkelteksten (voorwaarden, privacy, cookies,
sluitingsbanner, bezorgteksten) aan de tenant zelf. De NL-velden blijven de bron, ook als
de bakkerij een andere standaardtaal heeft: tenanttaal is niet automatisch inhoudstaal.
"""

from __future__ import annotations

from django.db import models

from core.managers import TenantQuerySet
from core.models import Tenant
from core.translation_content import CONTENT_FIELDS, source_hash
from core.translation_models import TranslatedText, translation_constraints

FAQ_TEXT_FIELDS = tuple(CONTENT_FIELDS["faq"])
TENANT_TEXT_FIELDS = tuple(CONTENT_FIELDS["tenant"])


class FaqItemTranslation(TranslatedText):
    """Eén vertaalde vraag of antwoord van één FAQ-item in één taal."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="faq_translations"
    )
    faq_item = models.ForeignKey(
        "shop.FaqItem", on_delete=models.CASCADE, related_name="translations"
    )
    field = models.CharField(max_length=32, choices=[(f, f) for f in FAQ_TEXT_FIELDS])

    class Meta:
        app_label = "shop"
        constraints = [
            models.UniqueConstraint(
                fields=["faq_item", "field", "language"], name="uniq_faq_translation"
            ),
            *translation_constraints("faq_translation", FAQ_TEXT_FIELDS),
        ]

    def source_tenant_id(self) -> int:
        return int(self.faq_item.tenant_id)


class TenantTextTranslation(TranslatedText):
    """Eén vertaalde vaste winkeltekst van de bakkerij in één taal; de tenant is de bron."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="text_translations"
    )
    field = models.CharField(max_length=32, choices=[(f, f) for f in TENANT_TEXT_FIELDS])

    class Meta:
        app_label = "shop"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "field", "language"], name="uniq_tenant_text_translation"
            ),
            *translation_constraints("tenant_text_translation", TENANT_TEXT_FIELDS),
        ]

    def source_tenant_id(self) -> int:
        return int(self.tenant_id)


def missing_shop_translations(tenant: Tenant, language: str) -> list[tuple[str, str, int]]:
    """Gevulde NL-winkelteksten zonder actuele vertaling: blokkeert de vrijgave van `language`.

    Geeft (soort, veld, bron-id) terug voor elke niet-lege tenanttekst, elk actief
    FAQ-item en elke actieve ophaallocatie met openingstijden zonder vertaling met de
    huidige bronhash. Leest alleen, vijf queries.
    """
    # audit: geen gebruikersactie - vrijgavecontrole leest alleen.
    from orders.models import PickupLocation, PickupLocationTranslation
    from shop.models import FaqItem

    current = {
        (row.field, 0): row.source_hash
        for row in TenantTextTranslation.objects.for_tenant(tenant).filter(language=language)
    }
    current.update(
        ((row.field, row.faq_item_id), row.source_hash)
        for row in FaqItemTranslation.objects.for_tenant(tenant).filter(language=language)
    )
    missing: list[tuple[str, str, int]] = []
    for field in TENANT_TEXT_FIELDS:
        value = str(getattr(tenant, field) or "")
        if value.strip() and current.get((field, 0)) != source_hash("tenant", field, value):
            missing.append(("tenant", field, tenant.pk))
    for item in FaqItem.objects.for_tenant(tenant).filter(is_active=True).order_by("pk"):
        for field in FAQ_TEXT_FIELDS:
            value = str(getattr(item, field) or "")
            if current.get((field, item.pk)) != source_hash("faq", field, value):
                missing.append(("faq", field, item.pk))
    hours = {
        row.location_id: row.source_hash
        for row in PickupLocationTranslation.objects.for_tenant(tenant).filter(
            language=language, field="opening_hours"
        )
    }
    for location in PickupLocation.objects.for_tenant(tenant).filter(is_active=True).order_by("pk"):
        value = location.opening_hours or ""
        if value.strip() and hours.get(location.pk) != source_hash(
            "pickup_location", "opening_hours", value
        ):
            missing.append(("pickup_location", "opening_hours", location.pk))
    return missing
