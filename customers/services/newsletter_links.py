"""Afmeldcapabilities voor lezers zonder account of bestelling."""

from __future__ import annotations

from typing import Any

from django.core import signing
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction

from core.models import Tenant
from core.services.host_urls import host_url
from core.services.legacy_signing import loads_met_oude_sleutels
from customers.models import NewsletterConsent
from customers.services.newsletter_consent import (
    MAILBOX_PROOF_SALT,
    MailboxContext,
    confirm_newsletter,
    unsubscribe_newsletter,
)
from gifts.models import GiftGrant

SALT = "newsletter-unsubscribe-v1"
MAX_AGE = 365 * 24 * 60 * 60
MAILBOX_SCOPE = "newsletter-mailbox-unsubscribe"
# Vaste tekst van de knop op de afmeldpagina; herinschrijven is een bewuste opt-in.
RESUBSCRIBE_TEXT_VERSION = "afmeldpagina-toch-weer-aanmelden-v1"


class InvalidNewsletterLink(ValueError):
    def __init__(self) -> None:
        super().__init__("Deze afmeldlink is ongeldig of verlopen.")


def make_unsubscribe_url(tenant: Tenant, consent_id: int) -> str:
    consent = NewsletterConsent.objects.filter(tenant=tenant, pk=consent_id).first()
    if consent is None:
        raise InvalidNewsletterLink()
    token = signing.dumps(
        {"scope": "newsletter-unsubscribe", "tenant": tenant.pk, "consent": consent.pk}, salt=SALT
    )
    return f"{host_url(tenant.get_shop_domain())}/account/mail/afmelden/nieuwsbrief/{token}/"


def _clean_email(value: object) -> str:
    if not isinstance(value, str):
        raise InvalidNewsletterLink()
    email = value.strip().lower()
    try:
        validate_email(email)
    except ValidationError:
        raise InvalidNewsletterLink() from None
    return email


def make_mailbox_unsubscribe_url(tenant: Tenant, email: str) -> str:
    """Afmeldlink per tenant + adres, ook zonder NewsletterConsent (oude klantenlijst)."""
    token = signing.dumps(
        {"scope": MAILBOX_SCOPE, "tenant": tenant.pk, "email": _clean_email(email)}, salt=SALT
    )
    return f"{host_url(tenant.get_shop_domain())}/account/mail/afmelden/nieuwsbrief/{token}/"


def make_gift_unsubscribe_url(tenant: Tenant, grant_id: int) -> str:
    grant = GiftGrant.objects.filter(tenant=tenant, pk=grant_id).first()
    if grant is None:
        raise InvalidNewsletterLink()
    token = signing.dumps(
        {"scope": "gift-unsubscribe", "tenant": tenant.pk, "grant": grant.pk}, salt=SALT
    )
    return f"{host_url(tenant.get_shop_domain())}/account/mail/afmelden/nieuwsbrief/{token}/"


def _load(tenant: Tenant, token: str) -> dict[str, Any]:
    try:
        data = loads_met_oude_sleutels(token, salt=SALT, max_age=MAX_AGE)
    except (signing.BadSignature, ValueError, TypeError):
        raise InvalidNewsletterLink() from None
    if (
        not isinstance(data, dict)
        or type(data.get("tenant")) is not int
        or data["tenant"] != tenant.pk
    ):
        raise InvalidNewsletterLink()
    return data


def load_unsubscribe_email(tenant: Tenant, token: str) -> str:
    """Het genormaliseerde adres achter elk geldig afmeldtoken (adres, consent of cadeau)."""
    data = _load(tenant, token)
    if data.get("scope") == MAILBOX_SCOPE:
        return _clean_email(data.get("email"))
    return _clean_email(load_unsubscribe_token(tenant, token).email)


def load_unsubscribe_token(tenant: Tenant, token: str) -> NewsletterConsent | GiftGrant:
    data = _load(tenant, token)
    if data.get("scope") == "newsletter-unsubscribe" and type(data.get("consent")) is int:
        target: NewsletterConsent | GiftGrant | None = NewsletterConsent.objects.filter(
            tenant=tenant, pk=data["consent"]
        ).first()
    elif data.get("scope") == "gift-unsubscribe" and type(data.get("grant")) is int:
        target = GiftGrant.objects.filter(tenant=tenant, pk=data["grant"]).first()
    else:
        raise InvalidNewsletterLink()
    if target is None:
        raise InvalidNewsletterLink()
    return target


def _proof(tenant: Tenant, email: str, action: str) -> MailboxContext:
    return MailboxContext(
        signing.dumps(
            {"scope": f"newsletter-{action}", "tenant": tenant.pk, "email": email},
            salt=f"{MAILBOX_PROOF_SALT}.{action}",
        )
    )


@transaction.atomic
def unsubscribe_from_token(
    tenant: Tenant, token: str, *, requested: bool, source: str = "newsletter-link"
) -> NewsletterConsent:
    """Afmelden via de link of RFC 8058 one-click; idempotent, ook zonder consent-record.

    Lokaal (status, event, audit) in deze transactie; de Postmark-suppressie volgt na
    de commit en kan de afmelding nooit tegenhouden.
    """
    # audit: geen gebruikersactie - centrale consentservice logt de geverifieerde keuze.
    from notifications.services.broadcast_suppression import schedule_broadcast_suppression

    if requested is not True:
        raise InvalidNewsletterLink()
    email = load_unsubscribe_email(tenant, token)
    consent = unsubscribe_newsletter(tenant, _proof(tenant, email, "unsubscribe"), source=source)
    schedule_broadcast_suppression(tenant, email, suppress=True)
    return consent


@transaction.atomic
def resubscribe_from_token(tenant: Tenant, token: str, *, requested: bool) -> NewsletterConsent:
    """Knop "Toch weer aanmelden": alleen na een eerdere afmelding, met hetzelfde token.

    Het token kwam in de mailbox aan, dus het is mailboxbewijs; de klik is de bewuste
    opt-in. Al bevestigd = idempotent. Zonder eerdere afmelding geen nieuwe inschrijving.
    """
    # audit: geen gebruikersactie - centrale consentservice logt de geverifieerde keuze.
    from notifications.services.broadcast_suppression import schedule_broadcast_suppression

    if requested is not True:
        raise InvalidNewsletterLink()
    email = load_unsubscribe_email(tenant, token)
    consent: NewsletterConsent | None = NewsletterConsent.objects.filter(
        tenant=tenant, email=email
    ).first()
    if consent is not None and consent.status == NewsletterConsent.Status.CONFIRMED:
        return consent
    if consent is None or consent.status != NewsletterConsent.Status.UNSUBSCRIBED:
        raise InvalidNewsletterLink()
    consent = confirm_newsletter(
        tenant,
        _proof(tenant, email, "confirm"),
        source="newsletter-link-resubscribe",
        text_version=RESUBSCRIBE_TEXT_VERSION,
        explicit_resubscribe=True,
    )
    schedule_broadcast_suppression(tenant, email, suppress=False)
    return consent
