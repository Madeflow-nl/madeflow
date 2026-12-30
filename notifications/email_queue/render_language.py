"""Queue-mail renderen in de vastgelegde eventtaal (COMMIT_68, docs/features/meertaligheid.md).

Een producent kan in de bestaande `context_ids` één gereserveerde sleutel meegeven,
`communication_context_id`: de ID van de `CommunicationContext` uit COMMIT_67. De worker
leest die rij en rendert onderwerp, HTML en platte tekst onder `translation.override` in
haar taal; Django zet de vorige taal altijd terug, ook na een exception. Zonder sleutel
(oude payload, of een producent die nog niets nieuws stuurt) rendert hij NL, precies als
vroeger. Een sleutel die niet bij deze tenant en ontvanger hoort is permanent fout:
liever geen mail dan een mail in een verkeerde taal. Pacing, retry en dead-letter geven
`context_ids` ongewijzigd door, dus de referentie reist vanzelf mee.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from django.utils import translation

from notifications.communication_models import CommunicationContext, normalize_recipient

CONTEXT_REF_KEY = "communication_context_id"
LEGACY_LANGUAGE = "nl"


# Expliciete presentatietaal voor datums en bedragen in een mail (COMMIT_82). Alleen gezet
# binnen een render met vastgelegde taal; daarbuiten blijft het NL, zodat de taal van een
# medewerker of request nooit in een klantmail doorlekt.
_PRESENTATIETAAL: ContextVar[str | None] = ContextVar("mail_presentatietaal", default=None)


@contextmanager
def presentatietaal(language: str) -> Iterator[str]:
    """Render onder `language`; taal en presentatietaal komen altijd terug, ook na een fout."""
    token = _PRESENTATIETAAL.set(language)
    try:
        with translation.override(language):
            yield language
    finally:
        _PRESENTATIETAAL.reset(token)


def huidige_presentatietaal() -> str:
    """De expliciet gezette presentatietaal, of NL buiten een mailrender."""
    return _PRESENTATIETAAL.get() or LEGACY_LANGUAGE


class MailContextInvalid(Exception):
    """De contextreferentie hoort niet bij deze tenant en ontvanger."""


def mail_language(tenant_id: int, context_ids: dict[str, Any], recipient: str) -> str:
    """Taal van deze queue-mail: de vastgelegde context, of NL voor een oude payload."""
    ref = context_ids.get(CONTEXT_REF_KEY)
    if ref is None:
        return LEGACY_LANGUAGE
    if type(ref) is not int or ref <= 0:
        raise MailContextInvalid("context_ref_invalid")
    context = CommunicationContext.objects.filter(tenant_id=tenant_id, pk=ref).first()
    if context is None or context.recipient != normalize_recipient(recipient):
        raise MailContextInvalid("context_ref_mismatch")
    return str(context.language)


@contextmanager
def render_in_mail_language(
    tenant_id: int, context_ids: dict[str, Any], recipient: str
) -> Iterator[str]:
    """Render binnen de eventtaal; de vorige taal komt altijd terug."""
    language = mail_language(tenant_id, context_ids, recipient)
    with presentatietaal(language):
        yield language
