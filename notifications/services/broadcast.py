"""Expliciete broadcast-route en blijvend bewijs voor providerafmeldingen."""

from __future__ import annotations

from email.utils import parseaddr
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.core.mail import EmailMultiAlternatives

from core.models import Tenant
from core.services.host_urls import host_url
from customers.models import NewsletterConsent
from customers.services.newsletter_links import InvalidNewsletterLink, load_unsubscribe_email
from notifications.exceptions import MailPermanent
from notifications.services.provider import active_provider


def broadcast_route(tenant: Tenant) -> dict[str, Any]:
    routes = getattr(settings, "NEWSLETTER_BROADCAST_ROUTES", {})
    route = routes.get(str(tenant.pk)) if isinstance(routes, dict) else None
    if (
        not isinstance(route, dict)
        or route.get("provider") != "postmark"
        or active_provider(tenant) != "postmark"
        or not tenant.email_provider
        or not tenant.sender_domain
        or route.get("sender_domain") != tenant.sender_domain
        or not isinstance(route.get("stream"), str)
        or not route["stream"].strip()
        or route["stream"] == "outbound"
        or type(route.get("server_id")) is not int
        or route["server_id"] <= 0
        or not getattr(settings, "POSTMARK_SERVER_TOKEN", "")
    ):
        raise MailPermanent("Geen geverifieerde broadcast-route voor deze bakkerij.")
    return dict(route)


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.urls: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self.urls.extend(value for key, value in attrs if key == "href" and value)


def _unsubscribe_url(msg: EmailMultiAlternatives, tenant: Tenant, recipient: str) -> str:
    parser = _Links()
    for content, mimetype in msg.alternatives:
        if mimetype == "text/html" and isinstance(content, str):
            parser.feed(content)
    prefix = f"{host_url(tenant.get_shop_domain())}/account/mail/afmelden/nieuwsbrief/"
    for url in parser.urls:
        if not url.startswith(prefix):
            continue
        parts = urlsplit(url)
        if parts.query or parts.fragment:
            continue
        token = parts.path.rstrip("/").rsplit("/", 1)[-1]
        try:
            email = load_unsubscribe_email(tenant, token)
        except InvalidNewsletterLink:
            continue
        if email == recipient.strip().lower() and url in msg.body:
            return url
    raise MailPermanent("Broadcast vereist een werkende afmeldlink in HTML en tekst.")


def _set_unsubscribe_headers(msg: EmailMultiAlternatives, url: str) -> None:
    """RFC 2369 + RFC 8058: de mailclient meldt met één POST af op onze eigen pagina.

    Staat de stream bij Postmark op `Postmark`, dan zet Postmark eigen headers en zijn
    deze niet aan te passen; zie docs/features/afmelden-een-klik.md.
    """
    msg.extra_headers["List-Unsubscribe"] = f"<{url}>"
    msg.extra_headers["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"


def prepare_list_broadcast(
    msg: EmailMultiAlternatives, tenant: Tenant, *, unsubscribe_url: str, tag: str
) -> dict[str, Any]:
    """Nieuwsbrief aan de klantenlijst (`send_newsletter`); ontvanger zonder consent mag.

    De caller heeft afgemelde consent en suppressies al overgeslagen. Fail-closed:
    route, één ontvanger, afzenderdomein en een werkende eigen afmeldlink in HTML en tekst.
    """
    route = broadcast_route(tenant)
    if len(msg.to) != 1 or msg.cc or msg.bcc:
        raise MailPermanent("Broadcast hoort bij één ontvanger.")
    recipient = msg.to[0].strip().lower()
    if NewsletterConsent.objects.filter(
        tenant=tenant, email=recipient, status="unsubscribed"
    ).exists():
        raise MailPermanent("Deze ontvanger is afgemeld.")
    if (
        parseaddr(msg.from_email)[1].rpartition("@")[2].lower()
        != tenant.sender_domain.removeprefix("mg.").lower()
    ):
        raise MailPermanent("Broadcast-afzender hoort niet bij deze bakkerij.")
    if _unsubscribe_url(msg, tenant, recipient) != unsubscribe_url:
        raise MailPermanent("Broadcast vereist de eigen afmeldlink van deze ontvanger.")
    _set_unsubscribe_headers(msg, unsubscribe_url)
    msg.esp_extra = {"MessageStream": route["stream"]}  # type: ignore[attr-defined]
    msg.metadata = {  # type: ignore[attr-defined]
        "tenant_id": str(tenant.pk),
        "newsletter_tag": tag[:64],
        "message_stream": route["stream"],
        "postmark_server_id": str(route["server_id"]),
    }
    msg.tags = ["newsletter"]  # type: ignore[attr-defined]
    return route


def prepare_broadcast(
    msg: EmailMultiAlternatives,
    tenant: Tenant,
    *,
    consent_id: int | None,
    gift_grant_id: int | None = None,
) -> dict[str, Any]:
    if gift_grant_id is not None:
        from gifts.models import GiftGrant
        from gifts.services.referral import GiftReferralError, referral_route, share_block_route

        grant = (
            GiftGrant.objects.filter(tenant=tenant, pk=gift_grant_id)
            .select_related("campaign")
            .first()
        )
        if grant is None:
            raise MailPermanent("Onbekende cadeauontvanger.")
        try:
            route = dict(
                (share_block_route if grant.source == "signup" else referral_route)(
                    tenant, grant.campaign
                )
            )
        except GiftReferralError:
            raise MailPermanent("Geen actuele cadeauvrijgave.") from None
        if (
            route["classification"] != "broadcast"
            or NewsletterConsent.objects.filter(
                tenant=tenant, email=grant.email, status="unsubscribed"
            ).exists()
        ):
            raise MailPermanent("Geen actuele broadcastvrijgave.")
        recipient = grant.email
    else:
        route = broadcast_route(tenant)
        if type(consent_id) is not int:
            raise MailPermanent("Geen bevestigde nieuwsbriefkeuze voor deze ontvanger.")
        consent = NewsletterConsent.objects.filter(
            tenant=tenant, pk=consent_id, status="confirmed"
        ).first()
        if consent is None:
            raise MailPermanent("Geen bevestigde nieuwsbriefkeuze voor deze ontvanger.")
        recipient = consent.email
    if msg.to != [recipient] or msg.cc or msg.bcc:
        raise MailPermanent("Broadcast hoort bij één geverifieerde ontvanger.")
    if (
        parseaddr(msg.from_email)[1].rpartition("@")[2].lower()
        != tenant.sender_domain.removeprefix("mg.").lower()
    ):
        raise MailPermanent("Broadcast-afzender hoort niet bij deze bakkerij.")
    url = _unsubscribe_url(msg, tenant, recipient)
    _set_unsubscribe_headers(msg, url)
    msg.esp_extra = {"MessageStream": route["stream"]}  # type: ignore[attr-defined]
    metadata = dict(getattr(msg, "metadata", {}))
    metadata.update(
        tenant_id=str(tenant.pk),
        # Niet "newsletter_consent_id": 21 tekens, Postmark staat er hooguit 20 toe.
        newsletter_consent=str(consent_id or ""),
        gift_grant_id=str(gift_grant_id or ""),
        message_stream=route["stream"],
        postmark_server_id=str(route["server_id"]),
    )
    msg.metadata = metadata  # type: ignore[attr-defined]
    return route


def record_broadcast_delivery(msg: EmailMultiAlternatives, tenant: Tenant | None) -> None:
    # audit: geen gebruikersactie - providerresultaat van bestaande verzendactie.
    from notifications.models import BroadcastDelivery

    metadata = getattr(msg, "metadata", {})
    stream = metadata.get("message_stream")
    message_id = getattr(getattr(msg, "anymail_status", None), "message_id", None)
    if tenant is None or not stream or not isinstance(message_id, str) or not message_id:
        return
    BroadcastDelivery.objects.get_or_create(
        tenant=tenant,
        provider_message_id=message_id,
        defaults={
            "email": msg.to[0],
            "stream": stream,
            "server_id": int(metadata["postmark_server_id"]),
        },
    )
