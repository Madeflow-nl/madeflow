"""Verkooppunt vastleggen of openbaar zetten (docs/features/winkelpaginas.md, "Verkooppunten")."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError

from customers.models import Customer
from customers.models_verkooppunt import Verkooppunt

if TYPE_CHECKING:
    from core.models import Tenant


def zet_verkooppunt(
    tenant: Tenant,
    *,
    klant: Customer,
    naam: str,
    plaats: str,
    soort: str,
    website: str = "",
    openbaar: bool = True,
    toestemming_op: date | None = None,
) -> Verkooppunt:
    """Maak of werk een verkooppunt bij; standaard openbaar."""
    # audit: geen gebruikersactie - aangeroepen door het beheercommando, dat zelf logt
    if klant.tenant_id != tenant.pk:
        raise ValidationError("Klant hoort bij een andere bakkerij.")
    punt = Verkooppunt.objects.for_tenant(tenant).filter(customer=klant).first() or Verkooppunt(
        tenant=tenant, customer=klant
    )
    punt.naam, punt.plaats, punt.soort, punt.website = naam, plaats, soort, website
    if toestemming_op is not None:
        punt.toestemming_op = toestemming_op
    punt.openbaar = openbaar
    punt.full_clean()
    punt.save()
    return punt
