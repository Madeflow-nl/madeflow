"""Melding in de bel als de koppeling met het boekhoudpakket stuk is (3 dec 2026).

Voor elk pakket dezelfde melding: wat er is, de reden en wat de bakker doet. Eén per storing; ze
sluit zodra de koppeling weer werkt of de bakker zelf ontkoppelt. Een storing of limiet bij het
pakket telt niet: dan is de koppeling nog goed en probeert MadeFlow het vanzelf opnieuw.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.urls import reverse

from alerts.models import Alert
from core.exceptions import AccountingConnectionError

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import AccountingConfig

ALERT_TYPE = "accounting_connection_broken"
LOGIN_EXPIRED = "De toegang van MadeFlow is verlopen of ingetrokken."
KEY_NOT_ACCEPTED = "Het pakket accepteert de koppelsleutel niet meer."
REMOVED_IN_PACKAGE = "De koppeling is in het pakket verwijderd."


def report_broken(config: AccountingConfig, reason: str) -> None:
    """Zet de melding aan; staat ze al open, dan blijft het die ene.

    Niet bij een koppeling die nog niet af is: wie net een verkeerde sleutel invult, ziet de fout
    al op het scherm.
    """
    # audit: geen gebruikersactie - gevolg van een geweigerde aanroep of een melding van het pakket
    if not config.is_active:
        return
    if is_broken(config.tenant):
        return
    label = config.get_provider_display()
    Alert.objects.create(
        tenant_id=config.tenant_id,
        alert_type=ALERT_TYPE,
        title=f"{label} werkt niet meer: koppel opnieuw",
        message=(
            f"{reason} MadeFlow kan nu niets in {label} boeken.\n"
            "Ga naar Instellingen > Boekhouding en koppel opnieuw met dezelfde administratie. "
            "Ontkoppel niet eerst: dan boekt MadeFlow wat nog wacht niet meer."
        ),
        link=reverse("core:settings_tab", kwargs={"tab": "boekhouding"}),
    )


def counts_as_attempt(exc: BaseException | None) -> bool:
    """Is dit een poging van het record zelf? Nee als het pakket de sleutel of login weigerde,
    ook als een pakketmodule die fout in een eigen fout verpakte."""
    while exc is not None:
        if isinstance(exc, AccountingConnectionError):
            return False
        exc = exc.__cause__
    return True


def is_broken(tenant: Tenant) -> bool:
    """Staat de melding open? Dan helpt alleen opnieuw koppelen."""
    return Alert.objects.filter(tenant=tenant, alert_type=ALERT_TYPE, is_read=False).exists()


def close_broken(tenant: Tenant) -> int:
    """Sluit de melding: de koppeling werkt weer, of de bakker heeft ontkoppeld."""
    # audit: geen gebruikersactie - gevolg van koppelen of ontkoppelen; die loggen zelf
    return Alert.objects.filter(tenant=tenant, alert_type=ALERT_TYPE, is_read=False).update(
        is_read=True
    )
