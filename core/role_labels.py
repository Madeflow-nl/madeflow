"""Weergavenamen van de rollen van een medewerker in de taal van de ingelogde persoon.

De opgeslagen rolsleutel (``TenantStaff.role``) en de Nederlandse ``ROLE_CHOICES`` blijven
ongewijzigd; mails, logboek en platformpagina's gebruiken ``get_role_display`` en houden hun
eigen taal. Alleen de schermen van de backoffice vertalen via deze functie.
"""

from __future__ import annotations

from django.utils.translation import pgettext

from core.models import TenantStaff


def role_label(role: str) -> str:
    """Rolnaam in de actieve taal; een onbekende sleutel komt ongewijzigd terug."""
    labels = {
        TenantStaff.ROLE_CASHIER: pgettext("rol", "Kassa"),
        TenantStaff.ROLE_EMPLOYEE: pgettext("rol", "Medewerker"),
        TenantStaff.ROLE_BAKER: pgettext("rol", "Productie"),
        TenantStaff.ROLE_OWNER: pgettext("rol", "Eigenaar"),
    }
    return labels.get(role, role)


def role_choices() -> list[tuple[str, str]]:
    """``ROLE_CHOICES`` met vertaalde namen, voor keuzelijsten in de backoffice."""
    return [(value, role_label(value)) for value, _nl in TenantStaff.ROLE_CHOICES]
