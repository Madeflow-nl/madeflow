"""Begrensde adapter; het bestaande externe nieuwsbriefscript is nog geen consumer."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from core.models import Tenant
from customers.models import NewsletterConsent
from customers.services.newsletter_links import make_unsubscribe_url


@dataclass(frozen=True)
class NewsletterReader:
    consent_id: int
    email: str
    unsubscribe_url: str


def newsletter_audience(tenant: Tenant) -> Iterator[NewsletterReader]:
    for consent in (
        NewsletterConsent.objects.filter(tenant=tenant, status="confirmed")
        .order_by("pk")
        .iterator()
    ):
        yield NewsletterReader(consent.pk, consent.email, make_unsubscribe_url(tenant, consent.pk))


def send_newsletter_to_reader(
    tenant: Tenant,
    consent_id: int,
    *,
    template_name: str,
    context: dict[str, Any],
) -> bool:
    # audit: geen gebruikersactie - adapter voor apart geautoriseerde nieuwsbriefverzending.
    from notifications.services import send_email
    from notifications.services.broadcast import broadcast_route

    broadcast_route(tenant)
    consent = NewsletterConsent.objects.filter(
        tenant=tenant, pk=consent_id, status="confirmed"
    ).first()
    if consent is None:
        return False
    context = {**context, "afmeld_url": make_unsubscribe_url(tenant, consent.pk)}
    return send_email(
        template_name,
        context,
        consent.email,
        tenant=tenant,
        email_type="newsletter",
        mail_classification="broadcast",
        newsletter_consent_id=consent.pk,
    )
