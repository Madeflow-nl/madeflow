"""Sleutels van een printbrug (PLAN_BONPRINTERS C5, ADR-0024 Regel 3).

De enige plek die een ruwe brugsleutel maakt of hasht. De sleutel wordt één keer teruggegeven bij
het aanmaken; database en logboek bevatten alleen de hash en de naam. Spiegel van
``orders/services/pakbon_print_agent.py`` met eigen voorvoegsel ``pbr_``.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, TypeGuard

from django.db import transaction
from django.utils import timezone

from core.services.activity_log import log_activity
from kassa.models_bonprinter import PrintBrug

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser

    from core.models import Tenant

_SECRET_BYTES = 32
_SECRET_PREFIX = "pbr_"
_SECRET_PATTERN = re.compile(r"^pbr_[A-Za-z0-9_-]{43}$")


@dataclass(frozen=True, slots=True)
class UitgegevenBrugsleutel:
    """Eenmalig resultaat: de ruwe sleutel staat bewust niet in ``repr``."""

    brug: PrintBrug
    raw_secret: str = field(repr=False)


def hash_brugsleutel(raw_secret: str) -> str:
    return hashlib.sha256(raw_secret.encode("utf-8")).hexdigest()


def is_geldige_vorm(raw_secret: object) -> TypeGuard[str]:
    return isinstance(raw_secret, str) and _SECRET_PATTERN.fullmatch(raw_secret) is not None


@transaction.atomic
def maak_printbrug(
    *, tenant: Tenant, naam: str, actor: AbstractBaseUser | None
) -> UitgegevenBrugsleutel:
    """Een nieuwe brug met een verse sleutel. Naam verplicht en uniek onder de actieve bruggen."""
    naam = naam.strip()
    if not naam:
        raise ValueError("Geef de printbrug een naam.")
    if PrintBrug.objects.for_tenant(tenant).filter(naam=naam, revoked_at__isnull=True).exists():
        raise ValueError(f"Er is al een actieve printbrug '{naam}'.")
    raw_secret = f"{_SECRET_PREFIX}{secrets.token_urlsafe(_SECRET_BYTES)}"
    brug = PrintBrug.objects.create(
        tenant=tenant, naam=naam, token_hash=hash_brugsleutel(raw_secret)
    )
    log_activity(
        tenant=tenant,
        actor=actor,
        action="printbrug_aangemaakt",
        target_type="printbrug",
        target_id=brug.pk,
        target_label=brug.naam,
    )
    return UitgegevenBrugsleutel(brug=brug, raw_secret=raw_secret)


def actieve_printbrug(*, tenant: Tenant | None, raw_secret: object) -> PrintBrug | None:
    """De actieve brug bij deze sleutel binnen deze tenant, anders ``None`` (fail-closed).

    Een misvormde sleutel of ontbrekende tenant kost geen query; een onbekende, ingetrokken of
    sleutel van een andere tenant geeft ``None`` na precies één query.
    """
    if tenant is None or not is_geldige_vorm(raw_secret):
        return None
    brug: PrintBrug | None = (
        PrintBrug.objects.for_tenant(tenant)
        .filter(token_hash=hash_brugsleutel(raw_secret), revoked_at__isnull=True)
        .first()
    )
    return brug


@transaction.atomic
def trek_printbrug_in(*, tenant: Tenant, brug_id: int, actor: AbstractBaseUser | None) -> bool:
    """Zet de brug uit; zijn sleutel werkt meteen niet meer. ``False`` als hij niet (meer) actief is."""
    brug = (
        PrintBrug.objects.for_tenant(tenant)
        .select_for_update()
        .filter(pk=brug_id, revoked_at__isnull=True)
        .first()
    )
    if brug is None:
        return False
    brug.revoked_at = timezone.now()
    brug.save(update_fields=["revoked_at"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="printbrug_ingetrokken",
        target_type="printbrug",
        target_id=brug.pk,
        target_label=brug.naam,
    )
    return True
