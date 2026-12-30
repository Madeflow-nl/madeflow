"""Acties op een bestaande levering: annuleren en opnieuw laten lezen.

Beide zijn fail-closed (ADR-0002 regel 2): een al bevestigde levering is
administratief SKAL-bewijs en mag niet muteren; opnieuw lezen kan niet zonder foto.
De buitendeur (view) vertaalt de ``ValueError`` naar een nette 400; deze service is
het vangnet voor callers die de view zouden overslaan.
"""

from __future__ import annotations

from django.utils.translation import gettext as _

from sourcing.models import BonControleStatus, Levering, LeveringStatus


def annuleer_levering(levering: Levering) -> None:
    """Zet een niet-bevestigde levering op geannuleerd.

    De foto blijft bewaard als bewijs (geen hard delete). Een bevestigde levering is
    onaantastbaar en levert een ``ValueError``.
    """
    # audit: geen gebruikersactie - de view (pakbon_annuleren) logt zelf.
    if levering.status == LeveringStatus.BEVESTIGD:
        raise ValueError(_("Een bevestigde levering kan niet worden geannuleerd."))
    levering.status = LeveringStatus.GEANNULEERD
    levering.save(update_fields=["status", "updated_at"])


def start_herlees_levering(levering: Levering) -> None:
    """Maak een niet-bevestigde levering klaar om opnieuw gelezen te worden.

    Reset de leesfout en zet de status terug op concept zodat de UI 'wordt gelezen'
    toont; de lees-worker (kick gebeurt in de view-laag) vervangt de regels idempotent.
    De rekencontrole gaat terug op ``onbekend``: tot de worker klaar is, horen de oude regels
    niet bij een "rond" dat bevestigen doorlaat (grens 1, koude blik 22 nov 2026).
    Fail-closed: zonder foto valt er niets te herlezen, en een bevestigde of geannuleerde
    levering blijft zoals hij is - beide leveren een ``ValueError``.
    """
    # audit: geen gebruikersactie - de view (pakbon_herlezen) logt zelf.
    if levering.status == LeveringStatus.BEVESTIGD:
        raise ValueError(_("Een bevestigde levering kan niet opnieuw worden gelezen."))
    if levering.status == LeveringStatus.GEANNULEERD:
        raise ValueError("Een geannuleerde levering kan niet opnieuw worden gelezen.")
    if not levering.foto:
        raise ValueError(_("Deze levering heeft geen foto om opnieuw te lezen."))
    levering.status = LeveringStatus.CONCEPT
    levering.leesfout = ""
    levering.controle_status = BonControleStatus.ONBEKEND
    levering.save(update_fields=["status", "leesfout", "controle_status", "updated_at"])
