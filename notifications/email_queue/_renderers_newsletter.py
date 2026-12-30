"""De laatste nieuwsbrief als welkomstmail voor een nieuwe lezer (broadcast-stream)."""

from __future__ import annotations

from typing import Any


def render_newsletter_latest(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    from customers.models import NewsletterConsent
    from customers.services.newsletter_links import make_unsubscribe_url
    from notifications.exceptions import MailPermanent
    from notifications.models import LatestNewsletter, NewsletterSend
    from notifications.services import _get_from_email
    from notifications.services.newsletter_latest import personalize

    consent_id = context_ids.get("newsletter_consent_id")
    consent = (
        NewsletterConsent.objects.filter(
            tenant_id=tenant_id, pk=consent_id, status=NewsletterConsent.Status.CONFIRMED
        )
        .select_related("tenant")
        .first()
        if type(consent_id) is int
        else None
    )
    if consent is None:
        raise MailPermanent("Geen bevestigde nieuwsbriefkeuze voor deze ontvanger.")
    edition_id = context_ids.get("edition_id")
    latest = (
        LatestNewsletter.objects.filter(tenant_id=tenant_id, pk=edition_id).first()
        if type(edition_id) is int
        else None
    )
    if latest is None:
        raise MailPermanent("De laatste nieuwsbrief is er niet meer.")
    if NewsletterSend.objects.filter(
        tenant_id=tenant_id,
        tag=latest.tag,
        email=consent.email,
        status=NewsletterSend.Status.VERSTUURD,
    ).exists():
        raise MailPermanent("Deze lezer kreeg deze editie al.")
    html, text = personalize(latest, make_unsubscribe_url(consent.tenant, consent.pk))
    return latest.subject, html, text, _get_from_email(consent.tenant)


def bewaar_welkom_verstuurd(tenant_id: int, context_ids: dict[str, Any], message_id: str) -> None:
    """Leg vast dat deze lezer de editie kreeg, zodat een volgende run hem overslaat."""
    from customers.models import NewsletterConsent
    from notifications.models import LatestNewsletter, NewsletterSend

    consent_id, edition_id = context_ids.get("newsletter_consent_id"), context_ids.get("edition_id")
    if type(consent_id) is not int or type(edition_id) is not int:
        return
    consent = NewsletterConsent.objects.filter(tenant_id=tenant_id, pk=consent_id).first()
    latest = LatestNewsletter.objects.filter(tenant_id=tenant_id, pk=edition_id).first()
    if consent is None or latest is None:
        return
    NewsletterSend.objects.update_or_create(
        tenant_id=tenant_id,
        tag=latest.tag,
        email=consent.email,
        defaults={
            "status": NewsletterSend.Status.VERSTUURD,
            "provider_message_id": message_id[:255],
        },
    )
