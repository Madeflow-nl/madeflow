"""Doorgeefmail: twee dagen na het ophalen van een cadeaubroodje (besluit sep 2026).

Het blok 'Een klein gebaar kan verder rijzen' stond eerst in de cadeaumail en de
bestelbevestiging; het is nu een eigen mail. De dagelijkse cron
(``send_gift_forward_mails``) kiest cadeaurechten waarvan de order minstens twee
dagen geleden is opgehaald, volgens hetzelfde patroon als ``send_review_requests``.

Voorwaarden, fail-closed en op drie momenten gecontroleerd (selectie, plannen
onder de grant-lock, en vlak vóór de provider onder de delivery-lock):

- de order staat op ready_pickup, ready_shipping of completed (nooit geannuleerd),
  is geen split parent en de afhaaldatum ligt minstens twee dagen terug;
- het recht is nog geldig en er is nog niet doorgegeven;
- de campagne is actief en loopt nog;
- de eigenaar is niet afgemeld;
- de vrijgave ``GIFT_SHARE_BLOCK_ROUTES`` (met ``GIFT_REFERRAL_ROUTES``) is open.

Precies één keer per recht: de duurzame ``GiftDelivery`` met sleutel
``gift:forward:<grant-id>`` (uniek per tenant) is de markering. Een permanente
weigering bij verzending plant niet opnieuw in.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from functools import partial
from typing import Any
from urllib.parse import quote

from django.db import transaction
from django.db.models import Exists, OuterRef, QuerySet
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.translation import gettext, gettext_noop

from branding.models import BrandKit
from core.models import Tenant
from customers.models import NewsletterConsent
from customers.services.newsletter_links import make_gift_unsubscribe_url
from gifts.models import GiftDelivery, GiftGrant
from gifts.services.credentials import InvalidGiftCredential, make_gift_token
from gifts.services.links import last_order_day
from gifts.services.mail_content import GiftMailContent, _origin
from notifications.context._brand import _build_brand_context
from notifications.email_queue.enqueue import enqueue
from notifications.exceptions import MailPermanent

FORWARD_MAIL_TYPE = "gift_forward"
FORWARD_KEY_PREFIX = "gift:forward:"
FORWARD_DELAY_DAYS = 2
FORWARD_ORDER_STATUSES = ("ready_pickup", "ready_shipping", "completed")
#: Vertaald bij het renderen, in de mailtaal (78T021).
FORWARD_SUBJECT = gettext_noop("Een klein gebaar kan verder rijzen")
GIFT_IMAGE_PATH = "/static/img/gifts/broodje-gouden-strik.webp"


def forward_delivery_key(grant_id: int) -> str:
    return f"{FORWARD_KEY_PREFIX}{grant_id}"


def forward_candidates(tenant: Tenant, today: date) -> QuerySet[GiftGrant]:
    """Laag 1: cadeaurechten die vandaag een doorgeefmail mogen krijgen.

    Alleen de database-voorwaarden; de vrijgave en het mailadres van de webshop
    controleert ``schedule_forward_mail`` per recht. Oudste afhaaldatum eerst.
    """
    now = timezone.now()
    candidates: QuerySet[GiftGrant] = (
        GiftGrant.objects.filter(
            tenant=tenant,
            order__isnull=False,
            order__status__in=FORWARD_ORDER_STATUSES,
            order__pickup_date__lte=today - timedelta(days=FORWARD_DELAY_DAYS),
            order__is_split_parent=False,
            issued_at__lte=now,
            expires_at__gt=now,
            campaign__is_active=True,
            campaign__starts_at__lte=now,
            campaign__ends_at__gt=now,
            referral__isnull=True,
        )
        .annotate(
            unsubscribed=Exists(
                NewsletterConsent.objects.filter(
                    tenant_id=OuterRef("tenant_id"),
                    email=OuterRef("email"),
                    status=NewsletterConsent.Status.UNSUBSCRIBED,
                )
            ),
            forward_planned=Exists(
                GiftDelivery.objects.filter(
                    tenant_id=OuterRef("tenant_id"),
                    grant_id=OuterRef("pk"),
                    delivery_key__startswith=FORWARD_KEY_PREFIX,
                )
            ),
        )
        .filter(unsubscribed=False, forward_planned=False)
        .order_by("order__pickup_date", "pk")
    )
    return candidates


def forward_block_reason(grant: GiftGrant, today: date) -> str:
    """Laag 2: lege string als de doorgeefmail mag, anders de reden (fail-closed).

    Leest de actuele toestand; verwacht ``tenant``, ``campaign`` en ``order`` op
    het recht. Wordt gebruikt bij plannen en opnieuw vlak vóór verzending.
    """
    from gifts.services.referral import GiftReferralError, share_block_route

    now = timezone.now()
    order = grant.order
    campaign = grant.campaign
    if order is None or order.tenant_id != grant.tenant_id:
        return "geen cadeauorder"
    if (
        order.status not in FORWARD_ORDER_STATUSES
        or order.is_split_parent
        or order.pickup_date is None
        or order.pickup_date > today - timedelta(days=FORWARD_DELAY_DAYS)
    ):
        return "order niet (lang genoeg) opgehaald"
    if not grant.issued_at <= now < grant.expires_at:
        return "recht verlopen"
    if not campaign.is_active or not campaign.starts_at <= now < campaign.ends_at:
        return "campagne loopt niet"
    if GiftGrant.objects.filter(tenant_id=grant.tenant_id, referred_by_id=grant.pk).exists():
        return "al doorgegeven"
    if NewsletterConsent.objects.filter(
        tenant_id=grant.tenant_id,
        email=grant.email,
        status=NewsletterConsent.Status.UNSUBSCRIBED,
    ).exists():
        return "afgemeld"
    try:
        share_block_route(grant.tenant, campaign)
        _origin(grant.tenant)
    except (GiftReferralError, InvalidGiftCredential):
        return "geen vrijgave"
    return ""


def _enqueue_forward(tenant_id: int, delivery_id: int) -> None:
    delivery = (
        GiftDelivery.objects.filter(tenant_id=tenant_id, pk=delivery_id)
        .select_related("grant__order", "tenant")
        .get()
    )
    enqueue(
        tenant_id=tenant_id,
        mail_type=FORWARD_MAIL_TYPE,
        recipient=delivery.grant.email,
        context_ids={"delivery_id": delivery.pk},
        idempotency_key=delivery.delivery_key,
        communication_context=_forward_mail_context(delivery),
    )


def _forward_mail_context(delivery: GiftDelivery) -> Any:
    """Mailcontext in de taal van de cadeaubestelling (78T021).

    De doorgeefmail volgt op het ophalen van een bestelling met het cadeau: die bestelling
    heeft een opgeslagen documenttaal. Cron draait zonder request, dus geen andere taal.
    `None` (uitrol uit of fout) laat de mail NL zoals vroeger.
    """
    from notifications.services.communication_context import context_voor_queue

    return context_voor_queue(
        tenant=delivery.tenant,
        event_key=delivery.delivery_key,
        recipient=delivery.grant.email,
        order=delivery.grant.order,
    )


@transaction.atomic
def schedule_forward_mail(tenant: Tenant, grant_id: int, *, today: date) -> bool:
    """Plan de doorgeefmail voor één recht; True alleen als hij nu nieuw gepland is.

    Lockt het recht, toetst ``forward_block_reason`` opnieuw en legt de markering
    vast. De queue krijgt na commit alleen het delivery-ID. Een tweede aanroep
    (ook parallel) plant niets.
    """
    # audit: geen gebruikersactie - dagelijkse cron plant een systeemmail, geen campagneactie.
    grant = (
        GiftGrant.objects.select_for_update(of=("self",))
        .select_related("tenant", "campaign", "order")
        .filter(tenant=tenant, pk=grant_id)
        .first()
    )
    if grant is None or forward_block_reason(grant, today):
        return False
    delivery, created = GiftDelivery.objects.get_or_create(
        tenant=tenant,
        delivery_key=forward_delivery_key(grant.pk),
        defaults={"grant": grant},
    )
    if created:
        transaction.on_commit(partial(_enqueue_forward, tenant.pk, delivery.pk))
    return created


@contextmanager
def gift_forward_guard(
    tenant_id: int,
    context_ids: dict[str, Any],
    recipient: str,
) -> Iterator[dict[str, str] | None]:
    """Houd de delivery-lock vast tot send en sent_at samen klaar zijn.

    Toetst vlak vóór de provider alles opnieuw; is doorgeven intussen niet meer
    mogelijk (geannuleerd, doorgegeven, afgemeld, vrijgave dicht), dan gaat er
    niets uit. Geeft de vrijgaveroute terug voor de routing.
    """
    # audit: geen gebruikersactie - queue-afhandeling van een geplande systeemmail.
    from gifts.services.referral import share_block_route

    with transaction.atomic():
        delivery = (
            GiftDelivery.objects.select_for_update()
            .filter(
                tenant_id=tenant_id,
                pk=context_ids.get("delivery_id"),
                delivery_key__startswith=FORWARD_KEY_PREFIX,
            )
            .first()
        )
        if delivery is None:
            raise MailPermanent("Onbekende doorgeefmail.")
        if delivery.sent_at is not None:
            yield None
            return
        grant = (
            GiftGrant.objects.filter(tenant_id=tenant_id, pk=delivery.grant_id)
            .select_related("tenant", "campaign", "order")
            .first()
        )
        if grant is None or recipient.strip().lower() != grant.email:
            raise MailPermanent("Doorgeefmail hoort bij een ander recht.")
        reason = forward_block_reason(grant, timezone.localdate())
        if reason:
            raise MailPermanent(f"Doorgeefmail vervalt: {reason}.")
        route = share_block_route(grant.tenant, grant.campaign)
        yield route
        delivery.sent_at = timezone.now()
        delivery.save(update_fields=["sent_at"])


def render_forward_mail(tenant: Tenant, delivery_id: int) -> GiftMailContent:
    """HTML en tekst van de doorgeefmail; alleen lezen, geen recht of consent.

    Eén knop naar de bestaande doorgeefpagina met een doelgebonden share-token;
    nooit de cadeaucode. Bij een broadcastvrijgave komt de afmeldlink erbij.
    """
    from gifts.services.referral import GiftReferralError, share_block_route

    delivery = (
        GiftDelivery.objects.filter(
            tenant=tenant, pk=delivery_id, delivery_key__startswith=FORWARD_KEY_PREFIX
        )
        .select_related("grant__campaign")
        .first()
    )
    brandkit = BrandKit.objects.filter(tenant=tenant).first()
    if delivery is None or brandkit is None:
        raise InvalidGiftCredential()
    grant = delivery.grant
    try:
        route = share_block_route(tenant, grant.campaign)
    except GiftReferralError:
        raise InvalidGiftCredential() from None
    origin = _origin(tenant)
    token = make_gift_token(tenant, grant.pk, purpose="share")
    context: dict[str, Any] = _build_brand_context(tenant, brandkit)
    subject = gettext(FORWARD_SUBJECT)
    context.update(
        subject=subject,
        first_name=grant.first_name,
        share_url=f"{origin}/cadeau/doorgeven/{quote(token, safe='')}/",
        gift_image_url=f"{origin}{GIFT_IMAGE_PATH}",
        last_share_day=last_order_day(grant.expires_at),
        afmeld_url=(
            make_gift_unsubscribe_url(tenant, grant.pk)
            if route["classification"] == "broadcast"
            else ""
        ),
    )
    return GiftMailContent(
        subject,
        render_to_string("emails/gift_forward.html", context),
        render_to_string("emails/gift_forward.txt", context),
    )
