"""Gedeelde abstracte basis voor vertaalrecords van eigen inhoud (docs/features/meertaligheid.md).

Elk domein (producten, pagina's) maakt een eigen concreet model met een echte FK naar zijn
bron; deze basis levert de gedeelde velden, de databasecontroles en de tenantguard.
"""

from __future__ import annotations

from typing import Any

from django.db import models

TRANSLATION_LANGUAGES = ("en", "de", "fr")


def translation_constraints(prefix: str, fields: tuple[str, ...]) -> list[models.BaseConstraint]:
    """Taal, veldallowlist en versie, afgedwongen door de database."""
    return [
        models.CheckConstraint(
            condition=models.Q(language__in=TRANSLATION_LANGUAGES),
            name=f"{prefix}_language_supported",
        ),
        models.CheckConstraint(
            condition=models.Q(field__in=fields), name=f"{prefix}_field_allowed"
        ),
        models.CheckConstraint(
            condition=models.Q(translation_version__gte=1), name=f"{prefix}_version_positive"
        ),
    ]


class TranslatedText(models.Model):
    """Gedeelde velden en tenantguard; elke subklasse heeft een echte FK naar haar bron."""

    language = models.CharField(max_length=2, choices=[(c, c) for c in TRANSLATION_LANGUAGES])
    text = models.TextField()
    source_hash = models.CharField(max_length=64)
    translation_version = models.PositiveIntegerField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

    def source_tenant_id(self) -> int:
        """Tenant van het bronobject; subklassen leggen vast via welke relatie."""
        raise NotImplementedError

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Fail-closed: het record hoort bij de tenant van de bron, nooit een andere."""
        if self.source_tenant_id() != getattr(self, "tenant_id", None):
            raise ValueError("Vertaling hoort bij de tenant van de bron.")
        super().save(*args, **kwargs)


def weiger_vertaalde_weergave(instance: models.Model) -> None:
    """Een instantie met vertaalde weergave wordt nooit teruggeschreven (COMMIT_42C001/43/44)."""
    if getattr(instance, "_vertaalde_weergave", False):
        raise ValueError("Inhoud met vertaalde weergave wordt nooit opgeslagen.")
