"""Weergavenamen van de bloksoorten in de taal van de ingelogde persoon.

``PageSection.TYPE_CHOICES`` blijft Nederlands (logboek en ``__str__`` gebruiken die); alleen het
tabblad Pagina's van de backoffice vertaalt via deze functies.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext as _

from pages.models import PageSection


def section_type_label(section_type: str) -> str:
    """Naam van een bloksoort in de actieve taal; een onbekende sleutel komt ongewijzigd terug."""
    labels = {
        PageSection.TYPE_HERO: _("Openingsbeeld met tekst"),
        PageSection.TYPE_TEKST: _("Tekst"),
        PageSection.TYPE_KAARTEN: _("Rij kaarten"),
        PageSection.TYPE_VRAGEN: _("Uitklapvragen"),
        PageSection.TYPE_TEKST_FOTO: _("Tekst naast foto"),
        PageSection.TYPE_PRODUCTEN: _("Producten uit de webshop"),
        PageSection.TYPE_LOCATIES: _("Waar je ons vindt"),
        PageSection.TYPE_RECENSIES: _("Recensies"),
        PageSection.TYPE_AGENDA: _("Agenda"),
        PageSection.TYPE_CONTACT: _("Contact"),
        PageSection.TYPE_WELKOM: _("Welkom met portret"),
        PageSection.TYPE_CATEGORIEEN: _("Categorieën als tegels"),
        PageSection.TYPE_NIEUW: _("Nieuw in de winkel"),
    }
    return labels.get(section_type, section_type)


def section_type_choices(tenant: Any = None) -> list[tuple[str, str]]:
    """``TYPE_CHOICES`` met vertaalde namen, voor de keuzelijst in de backoffice.

    Met een bakkerij erbij valt het agenda-blok weg zolang ``website_agenda_enabled``
    uit staat: zonder de tab Agenda is dat blok niet te vullen.
    """
    return [
        (value, section_type_label(value))
        for value, _nl in PageSection.TYPE_CHOICES
        if agenda_blok_mag(tenant) or value != PageSection.TYPE_AGENDA
    ]


def agenda_blok_mag(tenant: Any) -> bool:
    """Het agenda-blok bestaat alleen voor een bakkerij met de agenda-schakelaar aan."""
    return tenant is None or bool(tenant.website_agenda_enabled)
