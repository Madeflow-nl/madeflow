"""De laatste nieuwsbrief bewaren en na bevestigen aan een nieuwe lezer sturen.

Eén losse mail via de queue (broadcast-stream, eigen afmeldlink), kort ná de cadeaumail.
Fail-closed en idempotent: wie de editie al kreeg (`NewsletterSend`) of niet bevestigd is,
krijgt niets; de queue-sleutel maakt een herhaalde bevestiging tot dezelfde mail.
"""

from __future__ import annotations

import re
from datetime import datetime
from functools import partial

from django.db import transaction

from core.models import Tenant
from customers.models import NewsletterConsent
from notifications.exceptions import MailPermanent
from notifications.models import LatestNewsletter, NewsletterSend

MAIL_TYPE = "newsletter_latest"
#: Seconden na de cadeaumail; de rate-limiter pacet daarbovenop.
WELCOME_DELAY = 120
PLACEHOLDERS = ("{{{ pm:unsubscribe }}}", "{{ afmeldlink }}")


def store_latest_newsletter(
    tenant: Tenant,
    *,
    tag: str,
    subject: str,
    html: str,
    text: str,
    sent_at: datetime | None = None,
) -> LatestNewsletter:
    """Vervang de bewaarde editie. HTML en tekst moeten de afmeld-plaatshouder houden."""
    if not tag.strip() or len(tag) > 64 or not subject.strip():
        raise ValueError("Tag (hooguit 64 tekens) en onderwerp zijn verplicht.")
    for label, body in (("HTML", html), ("tekst", text)):
        if not any(mark in body for mark in PLACEHOLDERS):
            raise ValueError(f"De {label} mist de afmeldlink-plaatshouder.")
    if re.search(r"""src=["']cid:""", html):
        raise ValueError("Afbeeldingen moeten https-links zijn, geen cid-bijlagen.")
    latest, _ = LatestNewsletter.objects.update_or_create(
        tenant=tenant,
        defaults={
            "tag": tag.strip(),
            "subject": subject.strip(),
            "html": html,
            "text": text,
            "sent_at": sent_at,
        },
    )
    return latest


def personalize(latest: LatestNewsletter, url: str) -> tuple[str, str]:
    html, text = latest.html, latest.text
    for mark in PLACEHOLDERS:
        html, text = html.replace(mark, url), text.replace(mark, url)
    if any(mark in html or mark in text for mark in ("pm:unsubscribe", "{{ afmeldlink }}")):
        raise MailPermanent("Er bleef een afmeldplaatshouder staan.")
    return html, text


def schedule_latest_newsletter(tenant: Tenant, email: str) -> bool:
    """Plan de laatste editie voor een zojuist bevestigde lezer; True als er iets gepland is.

    De queue-taak wordt pas na commit gepubliceerd. Geen editie, geen broadcastroute of al ontvangen = niets.
    """
    from notifications.email_queue.enqueue import enqueue
    from notifications.services.broadcast import broadcast_route

    latest = LatestNewsletter.objects.filter(tenant=tenant).first()
    consent = NewsletterConsent.objects.filter(
        tenant=tenant, email=email.strip().lower(), status=NewsletterConsent.Status.CONFIRMED
    ).first()
    if latest is None or consent is None:
        return False
    if NewsletterSend.objects.filter(
        tenant=tenant, tag=latest.tag, email=consent.email, status=NewsletterSend.Status.VERSTUURD
    ).exists():
        return False
    try:
        broadcast_route(tenant)
    except MailPermanent:
        return False
    transaction.on_commit(
        partial(
            enqueue,
            tenant_id=tenant.pk,
            mail_type=MAIL_TYPE,
            recipient=consent.email,
            context_ids={"edition_id": latest.pk},
            idempotency_key=f"nl-welkom:{latest.tag}:{consent.pk}",
            countdown=WELCOME_DELAY,
            mail_classification="broadcast",
            newsletter_consent_id=consent.pk,
        )
    )
    return True
