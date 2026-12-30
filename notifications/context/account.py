"""Email-context bouwers voor account-welcome flows (B2B + consumer)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from django.utils.formats import date_format
from django.utils.text import capfirst
from django.utils.translation import gettext

from branding.models import BrandKit

from ._brand import _build_brand_context, _get_base_context
from ._helpers import _in_mailtaal

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from core.models import Tenant
    from customers.models import Customer


def _account_voordelen(account: CustomerAccount) -> list[str]:
    """Wat een klant met zijn account kan. Eén bron voor beide account-mails.

    Elke regel heeft een route die deze klant echt kan gebruiken. "Facturen
    downloaden" stond hier ooit maar het klantportaal heeft geen facturen-pagina
    (alleen een publieke betaallink uit een mail), dus die belofte is eruit. De
    vaste bestelling noemen we als iets dat je bij het bestellen kiest: het blok
    "Je vaste bestelling" op Mijn bestellingen verschijnt pas als er een is
    (`shop/views/recurring.py`, sinds COMMIT_21).
    """
    voordelen = [
        gettext("Je bestelgeschiedenis inzien"),
        gettext("Een eerdere bestelling met een klik opnieuw plaatsen"),
        gettext("Een vaste bestelling laten terugkomen, die kies je bij het bestellen"),
        gettext("Een bestelherinnering instellen op je vaste dag"),
        gettext("Je gegevens en e-mailvoorkeuren beheren"),
    ]
    if account.allows_on_account:
        voordelen.append(gettext("Bestellen op rekening"))
    return voordelen


#: Een maandag; de weekdagen voor de herinneringsknoppen tellen vanaf hier.
_MAANDAG = date(2024, 1, 1)


def _herinneringsdagen(dagen: list[dict[str, str]]) -> list[dict[str, str]]:
    """Knoppen maandag t/m zondag met de korte dagnaam in de mailtaal (77T020); NL "Ma" t/m "Zo"."""
    return [
        {**dag, "label": capfirst(date_format(_MAANDAG + timedelta(days=i), "D"))}
        for i, dag in enumerate(dagen)
    ]


@_in_mailtaal
def build_consumer_account_invite_context(
    *,
    tenant: Tenant,
    customer: Customer,
    invite_url: str,
    token_expiry_hours: int,
) -> dict[str, Any]:
    """Context voor de account-uitnodiging vanaf de bevestigingspagina.

    Zelfde mailtemplate als de welkomstmail, maar zonder CustomerAccount: het
    account bestaat pas nadat de ontvanger de link opent (R1-fix). Bewust geen
    B2B-blokken (prijscategorie, op rekening) - dit is de consumenten-funnel.
    """
    brandkit = BrandKit.load(tenant)
    context = _build_brand_context(tenant, brandkit)

    full_name = customer.name or ""
    shop_url = tenant.get_shop_url()
    login_url = f"{shop_url}/login/" if shop_url else ""

    context.update(
        {
            "subject": gettext("Maak je account aan bij %(naam)s") % {"naam": tenant.name},
            "preheader": gettext("Nog een klik, dan staat je account klaar"),
            "customer_name": full_name,
            "voornaam": full_name.split()[0] if full_name else "",
            "login_email": customer.email or "",
            "login_url": login_url,
            "login_url_display": login_url.replace("https://", "").rstrip("/"),
            "password_set_url": invite_url,
            "token_expiry_hours": token_expiry_hours,
            "is_migration": False,
            "is_invite": True,
            "price_category": "",
            "allows_on_account": False,
        }
    )
    return context


@_in_mailtaal
def build_signup_activation_context(
    *,
    tenant: Tenant,
    email: str,
    activate_url: str,
    token_expiry_hours: int,
) -> dict[str, Any]:
    """Context voor de activatiemail van een account zonder bestelling.

    Zelfde mailtemplate als de uitnodiging, maar zonder klantrecord en zonder
    naam: bij deze route kennen we alleen het e-mailadres dat de bezoeker
    intypte. De klant kiest zijn naam pas op de activeerpagina. Woordkeuze is
    "activeren", niet "afmaken" (`docs/features/account-aanmaken.md`).
    """
    brandkit = BrandKit.load(tenant)
    context = _build_brand_context(tenant, brandkit)

    shop_url = tenant.get_shop_url()
    login_url = f"{shop_url}/login/" if shop_url else ""
    signup_url = f"{shop_url}/account/aanmaken/" if shop_url else ""

    context.update(
        {
            "subject": gettext("Maak je account aan bij %(naam)s") % {"naam": tenant.name},
            "preheader": gettext("Nog een klik, dan staat je account klaar"),
            "customer_name": "",
            "voornaam": "",
            "login_email": email,
            "login_url": login_url,
            "login_url_display": login_url.replace("https://", "").rstrip("/"),
            "password_set_url": activate_url,
            "cta_text": gettext("Account aanmaken"),
            # Waar je een nieuwe link haalt als deze verloopt. Wachtwoord-vergeten
            # helpt hier niet: er is nog geen account, dus die route zwijgt.
            "signup_url": signup_url,
            "signup_url_display": signup_url.replace("https://", "").rstrip("/"),
            "token_expiry_hours": token_expiry_hours,
            "is_migration": False,
            "is_invite": False,
            "is_signup": True,
            "price_category": "",
            "allows_on_account": False,
        }
    )
    return context


@_in_mailtaal  # in de mailtaal (77T022); buiten een mailrender NL
def build_account_welcome_context(
    account: CustomerAccount,
    password_set_url: str,
    *,
    is_migration: bool = False,
) -> dict[str, Any]:
    """Build context for account welcome email."""
    tenant = account.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = _build_brand_context(tenant, brandkit)
    else:
        context = _get_base_context()

    from django.conf import settings as django_settings

    timeout_seconds = getattr(django_settings, "PASSWORD_RESET_TIMEOUT", 259200)
    token_expiry_hours = timeout_seconds // 3600

    full_name = account.customer.name or ""
    voornaam = full_name.split()[0] if full_name else ""

    # Account details
    price_category = ""
    if account.customer.price_category:
        price_category = account.customer.price_category.name

    login_email = account.user.email or account.customer.email or ""

    shop_url = tenant.get_shop_url() if tenant else ""
    login_url = f"{shop_url}/login/" if shop_url else ""
    login_url_display = login_url.replace("https://", "").rstrip("/") if login_url else ""

    context.update(
        {
            "account_voordelen": _account_voordelen(account),
            "subject": gettext("Welkom bij %(naam)s")
            % {"naam": tenant.name if tenant else gettext("de webshop")},
            "preheader": gettext("Stel je wachtwoord in om in te loggen"),
            "customer_name": full_name,
            "voornaam": voornaam,
            "login_email": login_email,
            "login_url": login_url,
            "login_url_display": login_url_display,
            "password_set_url": password_set_url,
            "token_expiry_hours": token_expiry_hours,
            "is_migration": is_migration,
            "price_category": price_category,
            "allows_on_account": account.allows_on_account,
            "payment_term_days": account.payment_term_days,
        }
    )

    return context


@_in_mailtaal
def build_consumer_welcome_context(
    account: CustomerAccount,
    reminder_days: list[dict[str, str]],
    orders_url: str,
    forgot_pw_url: str,
) -> dict[str, Any]:
    """Build context for consumer welcome email."""
    tenant = account.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = _build_brand_context(tenant, brandkit)
    else:
        context = _get_base_context()

    full_name = account.customer.name or ""
    voornaam = full_name.split()[0] if full_name else ""

    login_email = account.user.email or account.customer.email or ""

    voordelen = _account_voordelen(account)
    heeft_bestellingen = account.customer.orders.exists()

    context.update(
        {
            "account_voordelen": voordelen,
            "from_signup": not heeft_bestellingen,
            "cta_text": (
                gettext("Bekijk je bestellingen")
                if heeft_bestellingen
                else gettext("Naar je account")
            ),
            "subject": gettext("Welkom bij %(naam)s")
            % {"naam": tenant.name if tenant else gettext("de webshop")},
            "preheader": gettext("Je account staat klaar"),
            "voornaam": voornaam,
            "login_email": login_email,
            "reminder_days": _herinneringsdagen(reminder_days),
            "orders_url": orders_url,
            "forgot_pw_url": forgot_pw_url,
        }
    )

    return context
