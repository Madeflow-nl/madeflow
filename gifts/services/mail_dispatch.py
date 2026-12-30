"""Queue na commit; bij de daadwerkelijke verzending blijft de database leidend."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone, translation

from core.language_policy import normalize_language
from core.models import Tenant
from customers.models import NewsletterConsent
from gifts.models import GiftDelivery, GiftGrant
from notifications.email_queue.enqueue import enqueue
from notifications.exceptions import MailPermanent

if TYPE_CHECKING:
    from gifts.services.signup import GiftSignupResult

# Bevestigmail na aanmelden (ook de resend-variant): de sleutel ligt vast in de
# GiftDelivery, dus een queue-retry houdt hetzelfde mailtype.
CONFIRM_KEY_PREFIX = "gift:confirm"
CONFIRM_MAIL_TYPE = "gift_signup_confirm"


def gift_mail_type(delivery_key: str, source: str) -> str:
    """Mailtype voor een cadeaudelivery; de bevestigmail herken je aan de sleutel."""
    if delivery_key.startswith(CONFIRM_KEY_PREFIX):
        return CONFIRM_MAIL_TYPE
    return f"gift_{source}"


def _enqueue(tenant_id: int, delivery_id: int, taal: str = "") -> None:
    delivery = (
        GiftDelivery.objects.filter(tenant_id=tenant_id, pk=delivery_id)
        .select_related("grant", "tenant")
        .get()
    )
    enqueue(
        tenant_id=tenant_id,
        mail_type=gift_mail_type(delivery.delivery_key, delivery.grant.source),
        recipient=delivery.grant.email,
        context_ids={"delivery_id": delivery.pk},
        idempotency_key=delivery.delivery_key,
        communication_context=_gift_mail_context(delivery, taal),
    )


def _gift_mail_context(delivery: GiftDelivery, taal: str) -> Any:
    """Mailcontext in de taal van het verzoek dat deze mail veroorzaakt (78T021).

    De ontvanger heeft vaak geen account. Betrouwbaar bekend is de taal van het verzoek:
    bij aanmelden, de bevestigklik en opnieuw sturen die van de ontvanger zelf; bij
    doorgeven die van de gever, dezelfde taal als het voorbeeld dat hij net zag. Gasttaal
    onder de vrijgaveregel, anders de tenantstandaard. Eén context per delivery-sleutel, dus
    een retry houdt dezelfde taal. `None` (uitrol uit of fout) laat de mail NL zoals vroeger.
    """
    from notifications.services.communication_context import context_voor_queue

    return context_voor_queue(
        tenant=delivery.tenant,
        event_key=delivery.delivery_key,
        recipient=delivery.grant.email,
        guest_language=normalize_language(taal) or "",
    )


@transaction.atomic
def schedule_gift_mail(tenant: Tenant, result: GiftSignupResult) -> None:
    # audit: geen gebruikersactie - interne dispatch van reeds gelogde signup/referral/resend.
    if result.grant_id is None or not result.delivery_key:
        return
    grant = GiftGrant.objects.select_for_update().get(tenant=tenant, pk=result.grant_id)
    if result.mail_kind != grant.source:
        raise MailPermanent("Cadeaumail past niet bij het recht.")
    delivery, created = GiftDelivery.objects.get_or_create(
        tenant=tenant,
        delivery_key=result.delivery_key,
        defaults={"grant": grant},
    )
    if delivery.grant_id != grant.pk:
        raise MailPermanent("Cadeaumail hoort bij een ander recht.")
    if (
        result.delivery_key.startswith(CONFIRM_KEY_PREFIX)
        and grant.source != GiftGrant.Source.SIGNUP
    ):
        raise MailPermanent("Alleen een eigen aanmelding krijgt een bevestigmail.")
    if created:
        # De taal van dit verzoek, vastgelegd vóór de commit (na de request is ze weg).
        taal = translation.get_language() or ""
        transaction.on_commit(partial(_enqueue, tenant.pk, delivery.pk, taal))


def _check_signup_consent(mail_type: str, grant: GiftGrant, consent_status: str | None) -> None:
    """Fail-closed: de bevestigmail alleen bij pending, de cadeaumail pas na bevestigen.

    Een eerder bevestigd en later afgemeld adres houdt zijn cadeaumail (resend),
    zonder nieuwsbriefeffect. Geen consentrij = niets versturen.
    """
    status = NewsletterConsent.Status
    if mail_type == CONFIRM_MAIL_TYPE and consent_status != status.PENDING:
        raise MailPermanent("Bevestigmail past niet bij de aanmeldstatus.")
    if (
        mail_type == "gift_signup"
        and grant.source == GiftGrant.Source.SIGNUP
        and consent_status not in (status.CONFIRMED, status.UNSUBSCRIBED)
    ):
        raise MailPermanent("Cadeaumail pas na een bevestigde aanmelding.")


@contextmanager
def gift_delivery_guard(
    tenant_id: int,
    context_ids: dict[str, int],
    recipient: str,
    *,
    mail_type: str,
) -> Iterator[dict[str, str] | None]:
    """Houd één delivery-lock vast tot send+sent_at samen zijn afgerond.

    Hercontroleer tenant, mailbox, expiry, mailtype, aanmeldstatus en vrijgave direct
    vóór de provider. De bevestigmail gaat zonder campagneroute (transactioneel).
    Bij een sendfout wordt sent_at niet geschreven; bestaand retrybeleid blijft gelden.
    """
    # audit: geen gebruikersactie - queue-afhandeling, geen extra campagneactie.
    from gifts.services.referral import GiftReferralError, referral_route, share_block_route

    with transaction.atomic():
        delivery = (
            GiftDelivery.objects.select_for_update()
            .filter(tenant_id=tenant_id, pk=context_ids.get("delivery_id"))
            .first()
        )
        if delivery is None:
            raise MailPermanent("Onbekende cadeaumail.")
        if delivery.sent_at is not None:
            yield None
            return
        now = timezone.now()
        grant = (
            GiftGrant.objects.filter(
                tenant_id=tenant_id,
                pk=delivery.grant_id,
                issued_at__lte=now,
                expires_at__gt=now,
            )
            .select_related("tenant", "campaign")
            .first()
        )
        if grant is None or recipient.strip().lower() != grant.email:
            raise MailPermanent("Ongeldige of verlopen cadeaumail.")
        if mail_type != gift_mail_type(delivery.delivery_key, grant.source):
            raise MailPermanent("Cadeaumail past niet bij de verzending.")
        consent_status = (
            NewsletterConsent.objects.filter(tenant_id=tenant_id, email=grant.email)
            .values_list("status", flat=True)
            .first()
        )
        _check_signup_consent(mail_type, grant, consent_status)
        route: dict[str, str] = {}
        unsubscribed = consent_status == NewsletterConsent.Status.UNSUBSCRIBED
        referral = grant.source == GiftGrant.Source.REFERRAL
        if referral and unsubscribed:
            raise MailPermanent("Ontvanger is afgemeld voor campagneberichten.")
        if not unsubscribed and mail_type != CONFIRM_MAIL_TYPE:
            try:
                route = (referral_route if referral else share_block_route)(
                    grant.tenant, grant.campaign
                )
            except GiftReferralError:
                if referral:
                    raise MailPermanent("Cadeaumail heeft geen actuele vrijgave.") from None
        yield route
        delivery.sent_at = timezone.now()
        delivery.save(update_fields=["sent_at"])
