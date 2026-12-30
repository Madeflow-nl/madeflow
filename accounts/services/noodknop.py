"""Noodknop: iedereen uitloggen en alle agent-sleutels pauzeren.

Voor als er een inbraak of datalek wordt vermoed. Iedereen krijgt een nieuwe
sessiegeneratie (``UserSecurityState``), waardoor elke ingelogde sessie bij het
volgende verzoek vervalt (``SessionSecurityMiddleware``). Anonieme sessies, zoals
winkelmandjes van gasten, blijven bestaan. Vertrouwde kassa's blijven gekoppeld:
die loggen opnieuw in met de pincode. Agent-sleutels gaan op pauze (niet
ingetrokken); de eigenaar geeft ze vrij met de bestaande knop.

Zie docs/features/beveiligingsmeldingen.md.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from uuid import uuid4

from django.db import transaction

from accounts.models import UserSecurityState
from api.services.agent_anker import pauzeer_sleutels
from core.models import Tenant

logger = logging.getLogger(__name__)

# Vaste markering in de logregel; de beveiligingsmelding (lees.sh) telt hierop.
LOG_MARKER = "beveiliging_noodknop"


@dataclass(frozen=True)
class Noodknop:
    gebruikers: int
    sleutels: int


def druk_noodknop(reden: str) -> Noodknop:
    """Log iedereen uit en pauzeer alle agent-sleutels; geeft de aantallen."""
    # audit: geen gebruikersactie - noodmaatregel; de logregel hieronder is het spoor.
    with transaction.atomic():
        gebruikers = UserSecurityState.objects.update(generation=uuid4())
        # tenant-unscoped: de noodknop geldt bewust voor elke bakkerij in deze installatie.
        sleutels = sum(pauzeer_sleutels(tenant) for tenant in Tenant.objects.all())
    logger.warning(
        "%s reden=%s gebruikers=%d sleutels=%d", LOG_MARKER, reden[:200], gebruikers, sleutels
    )
    return Noodknop(gebruikers=gebruikers, sleutels=sleutels)
