"""Service-laag voor een contactbericht van de website: opslaan plus mailen.

Het record is leidend, de mail is de bezorging. ``send_email`` vangt zijn eigen fouten en geeft False terug, dus
een mailprobleem laat het bericht staan in plaats van het te verliezen.

De mail loopt via ``notifications.services.send_email``, met de tenant-routing
die DKIM- en SPF-mismatch voorkomt.
"""

from __future__ import annotations

from django.conf import settings

from branding.models import BrandKit
from core.logging import get_logger
from core.models import Tenant
from notifications.context._brand import _build_brand_context
from notifications.services import send_email

from ..models import ContactBericht

logger = get_logger(__name__)


def opslaan_en_mailen(
    *,
    tenant: Tenant,
    naam: str,
    email: str,
    bericht: str,
) -> ContactBericht:
    """Bewaar het bericht en stuur het naar de bakker.

    Waarheids-contract: het bericht wordt altijd opgeslagen en teruggegeven, ook
    als de mail niet aankomt. Heeft de tenant geen enkel adres, dan wordt de mail
    overgeslagen en blijft alleen het record over; dat is beter dan de bezoeker
    laten denken dat er niets is aangekomen.

    Reply-to is de afzender, zodat de bakker gewoon op de mail kan antwoorden.
    """
    # audit: geen gebruikersactie - een bezoeker van de website is geen
    # ingelogde gebruiker, en het activiteitenlog voedt het support-snapshot van
    # backoffice-handelingen. Het bericht zelf is het spoor.
    contactbericht = ContactBericht.objects.create(
        tenant=tenant,
        naam=naam,
        email=email,
        bericht=bericht,
    )

    bakker_adres = tenant.notification_email or settings.BAKERY_NOTIFICATION_EMAIL
    if not bakker_adres:
        logger.warning(
            "contact_bericht_mail_overgeslagen",
            bericht_id=contactbericht.pk,
            tenant_id=tenant.pk,
        )
        return contactbericht

    brand = _build_brand_context(tenant, BrandKit.load(tenant))
    verstuurd = send_email(
        template_name="emails/contact_bericht_bakker.html",
        context={
            **brand,
            "subject": f"Bericht via de website van {naam}",
            "naam": naam,
            "email": email,
            "bericht": bericht,
        },
        recipient_email=bakker_adres,
        reply_to=email,
        tenant=tenant,
        email_type="contact_bericht",
    )
    logger.info("contact_bericht_mail", bericht_id=contactbericht.pk, verstuurd=verstuurd)
    return contactbericht
