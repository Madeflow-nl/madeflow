"""Gecontroleerde eigen verzendmailteksten toepassen (COMMIT_39).

Typed adapter op de gedeelde kern `core/services/translation_import.py` voor
`VerzendmailsTranslation`. Het contract eist dezelfde invulvelden als de NL-tekst en het
model weigert elk onbekend invulveld. Importeren verstuurt of plant nooit een mail.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from core.models import Tenant
from core.services.translation_import import (
    ImportAdapter,
    ImportResult,
    TranslationImportItem,
    apply_translations,
)
from notifications.models import Verzendmails
from notifications.translation_models import VerzendmailsTranslation

MAIL_ADAPTERS = {
    "verzendmails": ImportAdapter(
        "verzendmails",
        lambda tenant: Verzendmails.objects.for_tenant(tenant),
        VerzendmailsTranslation,
        "verzendmails",
    ),
}


def import_mail_translations(
    *,
    tenant: Tenant,
    actor: Any,
    items: Sequence[TranslationImportItem],
    dry_run: bool = True,
) -> ImportResult:
    """Pas verzendmailvertalingen toe; zie `apply_translations`. Verstuurt niets."""
    return apply_translations(
        tenant=tenant, actor=actor, items=items, adapters=MAIL_ADAPTERS, dry_run=dry_run
    )
