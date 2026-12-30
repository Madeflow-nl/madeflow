"""Footer-context helper: afmeld- en voorkeuren-links voor klantmails.

Levert de twee URL's die de footer-actie-partial (`_footer_actions.html`) gebruikt:
- ``afmeld_url`` (alleen voor afmeldbare mailsoorten), naar de publieke afmeldpagina
  op het Customer-token (COMMIT_3).
- ``voorkeuren_url`` (alleen bij een actief account), een magic-link naar de
  instellingen-pagina (auto-login + ?doel=instellingen).

Maximaal 1 extra query: de account-lookup loopt via het al geladen customer-object.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from accounts.utils import account_for_customer
from core.services.host_urls import host_url

if TYPE_CHECKING:
    from core.models import Tenant
    from customers.models import Customer

# email_type -> afmeld-soort voor de afmeldpagina. Transactionele types staan er
# NIET in (-> geen afmeld-knop, hooguit de voorkeuren-knop).
EMAIL_TYPE_TO_SOORT: dict[str, str] = {
    "baking_reminder": "bak",
    "review_google": "review",
    "review_rating": "review",
    "order_reminder": "bestelherinnering",
}


def build_footer_context(
    customer: Customer | None,
    tenant: Tenant,
    *,
    afmeld_soort: str | None,
) -> dict[str, str]:
    """afmeld_url (alleen bij afmeld_soort) + voorkeuren_url (alleen bij actief account).

    Fail-closed: lege context bij een customer zonder e-mailadres of een tenant
    zonder shop-domein (de mail wordt dan toch niet zinvol verstuurd).
    """
    if customer is None or not customer.email:
        return {}

    shop_domain = tenant.get_shop_domain()
    if not shop_domain:
        return {}
    base = host_url(shop_domain)

    ctx: dict[str, str] = {}
    if afmeld_soort:
        ctx["afmeld_url"] = (
            f"{base}/account/mail/afmelden/{customer.email_pref_token}/{afmeld_soort}/"
        )

    account = account_for_customer(customer)
    if account is not None and account.is_active:
        from accounts.views import make_shop_auto_login_token

        token = make_shop_auto_login_token(account.user_id)
        ctx["voorkeuren_url"] = f"{base}/account/auto-login/{token}/?doel=instellingen"

    return ctx
