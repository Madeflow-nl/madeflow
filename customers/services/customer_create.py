from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import IntegrityError

from core.services.activity_log import log_activity
from customers.models import Customer

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant


def customer_with_email_exists(
    tenant: Tenant, email: str, exclude_customer_id: int | None = None
) -> bool:
    """Return True als deze tenant al een klant met dit e-mailadres heeft.

    Lege of whitespace-only e-mail telt nooit als "bestaat al": de unique
    constraint staat lege e-mails toe (conditie ``email__gt=""``), dus die
    mogen niet als duplicaat gelden. Match is case-insensitief (``iexact``)
    omdat de constraint op ``Lower(email)`` staat. ``exclude_customer_id``
    sluit de klant zelf uit (bewerken: het eigen adres is geen duplicaat).
    """
    return find_customer_by_email(tenant, email, exclude_customer_id) is not None


def find_customer_by_email(
    tenant: Tenant, email: str, exclude_customer_id: int | None = None
) -> Customer | None:
    """Geef de klant van deze tenant met dit e-mailadres, of None.

    Zelfde match als de unique constraint: case-insensitief, lege of
    whitespace-only e-mail matcht nooit. Voedt de "Bedoel je deze klant?"-
    suggestie bij aanmaken; ``exclude_customer_id`` sluit de klant zelf uit.
    """
    if not email or not email.strip():
        return None
    qs = Customer.objects.for_tenant(tenant).filter(email__iexact=email.strip())
    if exclude_customer_id is not None:
        qs = qs.exclude(pk=exclude_customer_id)
    klant: Customer | None = qs.first()
    return klant


def create_customer(
    *,
    tenant: Tenant,
    name: str,
    email: str,
    phone: str = "",
    actor: AbstractBaseUser | AnonymousUser | None = None,
    request: HttpRequest | None = None,
) -> Customer:
    """Maak een klant aan, of geef de bestaande terug bij een e-mail-duplicaat.

    Garandeert:
    - **Nooit dubbel op e-mail**: bestaat er al een klant met dit e-mailadres
      (case-insensitief) binnen de tenant, dan wordt die teruggegeven; er komt
      geen tweede record bij. Lege e-mail is hiervan uitgezonderd (constraint
      staat lege e-mails toe), die maakt altijd een nieuw record.
    - **Race-veilig**: tussen de bestaan-check en de create kan een parallelle
      request dezelfde klant aanmaken; de DB-constraint vangt dat af en we lezen
      de winnaar opnieuw in plaats van de request te laten crashen.
    - **Gelogd**: een nieuw aangemaakte klant schrijft een ActivityLog
      (``customer_created``). Een teruggegeven bestaande klant logt niet.
    """
    normalized_email = email.strip()
    if normalized_email:
        bestaande: Customer | None = (
            Customer.objects.for_tenant(tenant).filter(email__iexact=normalized_email).first()
        )
        if bestaande is not None:
            return bestaande

    try:
        klant = Customer.objects.create(
            tenant=tenant,
            name=name,
            email=normalized_email,
            phone=phone,
        )
    except IntegrityError:
        winnaar: Customer | None = (
            Customer.objects.for_tenant(tenant).filter(email__iexact=normalized_email).first()
        )
        if winnaar is None:
            raise
        return winnaar

    log_activity(
        tenant=tenant,
        actor=actor,
        action="customer_created",
        target_type="customer",
        target_id=klant.id,
        target_label=klant.display_name,
        request=request,
    )
    return klant
