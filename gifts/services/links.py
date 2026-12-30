"""De bestelknop uit een cadeaumail: gewone bestelflow met het cadeau in het fragment.

Read-only. Het fragment gaat nooit naar de server (ook niet naar logs of een
linkscanner die alleen de GET doet); de webshop-JS leest het, bewaart het per
tabblad in sessionStorage en haalt het meteen uit de adresbalk. ``#cadeau=`` staat
altijd vooraan, zodat de bestaande telemetrieredactie op dat prefix alles erna wist.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from urllib.parse import urlencode

from django.utils import timezone

from core.models import Tenant
from gifts.models import GiftGrant
from gifts.services.credentials import InvalidGiftCredential, make_gift_token

ORDER_START_PATH = "/bestellen/start/"
CONFIRM_PAGE_PATH = "/cadeau/aangemeld/"


def gift_order_path(tenant: Tenant, grant: GiftGrant) -> str:
    """Relatief pad naar de bestelflow met alleen het checkouttoken in het fragment.

    Sinds sep 2026 bevestigt de aparte bevestigmail de aanmelding; de bestelknop
    draagt geen confirm-token meer. Oude mails met `&bevestig=` blijven werken via
    static/js/webshop/gift-link.js tot hun codes verlopen.
    """
    token = make_gift_token(tenant, grant.pk, purpose="checkout")
    return f"{ORDER_START_PATH}#{urlencode([('cadeau', token)])}"


def gift_confirm_path(tenant: Tenant, grant: GiftGrant) -> str:
    """Relatief pad naar de bedankpagina met alleen het confirm-token in het fragment.

    Uitsluitend voor een eigen aanmelding: een ontvanger van een doorgegeven cadeau
    wordt nooit aangemeld en krijgt dus geen bevestiglink (InvalidGiftCredential).
    De pagina bevestigt via een aparte POST; de GET van deze link muteert niets.
    """
    if grant.source != GiftGrant.Source.SIGNUP:
        raise InvalidGiftCredential()
    token = make_gift_token(tenant, grant.pk, purpose="confirm")
    return f"{CONFIRM_PAGE_PATH}#{urlencode([('bevestig', token)])}"


def last_order_day(expires_at: datetime) -> date:
    """Laatste hele dag waarop bestellen nog kan, in de lokale tijdzone.

    De code vervalt op een tijdstip; "tot en met <datum>" moet dan de hele dag
    kloppen. Daarom de dag vóór de lokale vervaldatum (ook bij verval om 00:00).
    """
    return timezone.localtime(expires_at).date() - timedelta(days=1)
