"""URL naar de pagina waar de klant een bestelling alsnog kan betalen.

Eigen module omdat twee mail-paden dezelfde URL nodig hebben (de cron
``send_order_reminders`` en de queue-renderer ``render_payment_failed``) en die
paden eerder ieder hun eigen variant bouwden, allebei fout: de een linkte naar
een POST-only endpoint, de ander gaf een pad zonder host.

Zusje van ``invoice_pay_page.py``; zelfde reden om niet op ``settings.SITE_URL``
te leunen (dat is de backoffice-host, niet de winkel van de tenant).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.conf import settings

from core.services.host_urls import host_url

if TYPE_CHECKING:
    from orders.models import Order


def build_order_pay_url(order: Order) -> str:
    """Absolute URL van de pagina met de knop "Opnieuw betalen".

    Waarheids-contract: bouwt uitsluitend uit het opgeslagen tracking-token en
    het tenant-domein, zonder externe call of request-context, zodat ook de
    mail-queue-renderer (die geen externe calls mag doen) hem kan gebruiken.
    Geeft een lege string als er geen token of geen host is; de mail-templates
    laten de knop dan weg.

    Wijst bewust naar ``/betaling/mislukt/<token>/`` en NIET naar
    ``/betaling/opnieuw/<token>/``: dat tweede endpoint is POST-only, want een
    GET die een betaling aanmaakt zou bij elke mail-prefetch of linkscanner een
    payment opleveren. Een klik in een mail is een GET, dus die link gaf een
    kale 405. De klant landt nu op de pagina waar de knop staat en klikt daar;
    die knop doet de POST.

    ``get_shop_domain()`` regelt de terugval zelf (``<slug>.madeflow.nl`` zolang
    er geen geverifieerd eigen domein is), dus die MOET je altijd aanroepen. Een
    eigen "heeft de tenant een domein"-guard levert de backoffice-host of een
    kaal pad op, en daar bestaat deze route niet.
    """
    if not order.tracking_token:
        return ""
    tenant = order.tenant
    shop_domain = tenant.get_shop_domain() if tenant else ""
    base = host_url(shop_domain) if shop_domain else settings.SITE_URL.rstrip("/")
    if not base:
        return ""
    return f"{base}/betaling/mislukt/{order.tracking_token}/"
