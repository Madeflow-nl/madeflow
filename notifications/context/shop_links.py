"""Links in klantmails naar de webshop: één plek (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_23).

Sinds COMMIT_21 is Mijn bestellingen de agenda, met het blok "Je vaste bestelling" (anker
`#vaste-bestelling`). De host komt altijd van de tenant (`tenant.get_shop_domain()`), nooit uit
een verzoek; zonder shop-domein geen link (lege string, de template laat de knop dan weg).
"""

from __future__ import annotations

from core.services.host_urls import host_url


def vaste_bestelling_url(shop_domain: str) -> str:
    """Knop "Beheer je vaste bestelling": het blok op Mijn bestellingen, of "" zonder shop."""
    return f"{host_url(shop_domain)}/account/bestellingen/#vaste-bestelling" if shop_domain else ""


def bestelling_url(shop_domain: str, order_id: int) -> str:
    """Knop "Bekijk deze bestelling": de pagina van die ene bestelling, of "" zonder shop."""
    return f"{host_url(shop_domain)}/account/bestellingen/{order_id}/wijzig/" if shop_domain else ""
