"""IndexNow: zoekmachines direct laten weten dat een winkelpagina veranderde.

Docs: docs/features/winkelpaginas.md, "IndexNow". Een wijziging aan een product of prijs zet
het adres in de wachtrij (``meld``, na de commit); de cron ``ping_indexnow`` stuurt elk uur
alles van een bakkerij in één verzoek door (``verstuur``). Faalt stil met een log: een
onbereikbare dienst mag het opslaan in de backoffice nooit hinderen.

Elk adres gaat mee op de basis van nu: na een domeinwissel (``winkel_op_hoofddomein``) kan er
nog een melding met het oude host in de wachtrij staan, en IndexNow weigert dan het hele
verzoek als één adres niet bij ``host`` hoort (422).
"""

from __future__ import annotations

import logging
from datetime import timedelta
from urllib.parse import urlsplit

import requests
from django.conf import settings
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant
from products.models import Product
from shop.models import IndexNowMelding
from shop.services.winkel_toegang import canonieke_basis_voor_tenant

logger = logging.getLogger(__name__)

ENDPOINT = "https://api.indexnow.org/indexnow"
MAX_LEEFTIJD = timedelta(days=7)
TIMEOUT = 10


def adres_van(product: Product) -> str:
    """De absolute winkelpagina van een product (of de ouder van een zak), of leeg."""
    hoofd = product.parent if product.parent_id else product
    if hoofd is None or not hoofd.slug:
        return ""
    basis = canonieke_basis_voor_tenant(product.tenant)
    return (
        f"{basis}{reverse('shop-winkel-product', args=[hoofd.slug], urlconf='shop.urls')}"
        if basis
        else ""
    )


def meld(product: Product) -> None:
    """Zet de pagina van dit product in de wachtrij zodra de transactie geslaagd is."""
    # audit: geen gebruikersactie - bijwerking van het opslaan van een product, dat zelf gelogd wordt
    if not settings.INDEXNOW_KEY or not product.tenant.winkelpaginas_aan:
        return
    _wachtrij(product.tenant_id, adres_van(product))


def meld_pad(tenant: Tenant, naam: str, args: list[str]) -> None:
    """Zet een andere winkelpagina (bijv. een vraagpagina) in de wachtrij na de commit."""
    # audit: geen gebruikersactie - bijwerking van een vulactie die zelf gelogd wordt
    if not settings.INDEXNOW_KEY or not tenant.winkelpaginas_aan:
        return
    basis = canonieke_basis_voor_tenant(tenant)
    if basis:
        _wachtrij(tenant.pk, f"{basis}{reverse(naam, args=args, urlconf='shop.urls')}")


def _wachtrij(tenant_id: int, url: str) -> None:
    if not url:
        return

    def _zet() -> None:
        try:
            with transaction.atomic():
                IndexNowMelding.objects.get_or_create(tenant_id=tenant_id, url=url)
        except IntegrityError:
            pass  # gelijktijdig al gemeld

    transaction.on_commit(_zet)


def op_huidige_basis(urls: list[str], basis: str) -> list[str]:
    """Elk adres met het pad op ``basis`` (het domein van nu), zonder dubbele, volgorde bewaard."""
    uit: list[str] = []
    for url in urls:
        nieuw = f"{basis}{urlsplit(url).path}"
        if nieuw not in uit:
            uit.append(nieuw)
    return uit


def verstuur(tenant: Tenant) -> int:
    """Stuur de wachtrij van een bakkerij door; geeft het aantal doorgegeven adressen."""
    # audit: geen gebruikersactie - cron ping_indexnow
    sleutel = settings.INDEXNOW_KEY
    rijen = IndexNowMelding.objects.for_tenant(tenant)
    rijen.filter(aangemaakt_op__lt=timezone.now() - MAX_LEEFTIJD).delete()
    meldingen = list(rijen.order_by("id")[:10000])
    basis = canonieke_basis_voor_tenant(tenant)
    if not sleutel or not meldingen or not basis:
        return 0
    host = basis.removeprefix("https://")
    urls = op_huidige_basis([m.url for m in meldingen], basis)
    payload = {
        "host": host,
        "key": sleutel,
        "keyLocation": f"{basis}{reverse('shop-winkel-indexnow', urlconf='shop.urls')}",
        "urlList": urls,
    }
    try:
        antwoord = requests.post(ENDPOINT, json=payload, timeout=TIMEOUT)
    except requests.RequestException:
        logger.warning("IndexNow onbereikbaar voor %s", tenant.slug, exc_info=True)
        return 0
    if antwoord.status_code not in (200, 202):
        logger.warning("IndexNow weigerde %s: %s", tenant.slug, antwoord.status_code)
        return 0
    IndexNowMelding.objects.for_tenant(tenant).filter(pk__in=[m.pk for m in meldingen]).delete()
    return len(urls)
