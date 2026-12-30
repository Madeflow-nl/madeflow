"""URL naar de publieke betaalpagina van een factuur.

Eigen module omdat mail (COMMIT_6), PDF (COMMIT_7) en de backoffice-kopieerknop
(COMMIT_8) dezelfde URL nodig hebben, en ``orders/services/invoice_email.py`` al
tegen zijn grootte-budget aanzit.

De pagina staat op de shop-host van de tenant, net als de Mollie-webhook-URL in
``invoice_email.py``: ``settings.SITE_URL`` is een globale platform-waarde en
zou de klant naar een andere bakker sturen.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.conf import settings

from core.services.host_urls import host_url

if TYPE_CHECKING:
    from orders.models import Invoice

#: Pad-prefix van de betaalpagina; ook gebruikt door ``shop/urls.py``.
PAY_PAGE_PREFIX = "betaal/f"


def invoice_pay_path(invoice: Invoice) -> str:
    """Relatief pad van de betaalpagina (zonder host)."""
    return f"/{PAY_PAGE_PREFIX}/{invoice.pay_token}/"


def build_invoice_pay_url(invoice: Invoice) -> str:
    """Absolute URL van de betaalpagina op de shop-host van de tenant.

    Waarheids-contract: bouwt uitsluitend uit het opgeslagen token en het
    tenant-domein, zonder externe call of request-context, zodat ook de
    mail-queue-renderer (die geen externe calls mag doen) hem kan gebruiken.

    ``get_shop_domain()`` regelt de terugval zelf (``<slug>.madeflow.nl`` zolang
    er geen geverifieerd eigen domein is), dus die MOET je altijd aanroepen.
    Een eigen "heeft de tenant een domein"-guard met ``settings.SITE_URL`` als
    terugval levert de BACKOFFICE-host op, en daar bestaat deze route niet: dat
    gaf een 404 op de link in de mail (gevonden op de feature-server, 26 jul
    2026). ``SITE_URL`` blijft alleen het allerlaatste vangnet.
    """
    shop_domain = invoice.tenant.get_shop_domain()
    base = host_url(shop_domain) if shop_domain else settings.SITE_URL.rstrip("/")
    return f"{base}{invoice_pay_path(invoice)}"


def invoice_pay_page_available(invoice: Invoice) -> bool:
    """Heeft deze factuur een zinvolle betaalpagina?

    Fail-closed: creditnota's en al betaalde facturen krijgen geen betaalroute,
    en zonder token (data van vóór de migratie) is er geen URL te bouwen.
    """
    return bool(invoice.pay_token) and not invoice.is_credit_note and not invoice.is_paid
