"""Celery-task voor de email-queue: `send_email_task`.

Eén task voor alle uitgaande mails. Dispatch naar mail-type-specifieke renderer
via `MAIL_TYPE_REGISTRY`. Idempotency via Redis SETNX (24u TTL). Provider-fouten
(Mailgun + Postmark) geclassificeerd naar drie types die Celery's autoretry sturen.

Voor de eerste echte caller (COMMIT_5 ready-for-pickup): registreer een renderer
in `MAIL_TYPE_REGISTRY`, voeg het mail_type toe aan enqueue-callers. Geen
wijziging aan deze task nodig.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from datetime import datetime
from email.mime.image import MIMEImage
from email.utils import parsedate_to_datetime
from typing import Any

from anymail.exceptions import AnymailRequestsAPIError
from celery import Task, shared_task
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.utils import timezone

from core.logging import get_logger
from core.models import Tenant
from notifications.email_message import (
    _apply_tracking,
    _inline_email_logo,
)
from notifications.email_queue._redis import get_redis
from notifications.email_queue.alerts import is_provider_alert_worthy, send_provider_alert
from notifications.email_queue.rate_limit import acquire as acquire_rate_token
from notifications.email_queue.render_language import (
    CONTEXT_REF_KEY,
    MailContextInvalid,
    render_in_mail_language,
)
from notifications.exceptions import (
    MailError,
    MailPermanent,
    MailRateLimit,
    MailTransient,
)
from notifications.mail_routing import apply_routing
from notifications.provider_metadata import CONTEXT_REF_FIELD
from notifications.services.provider import connection_for

logger = get_logger(__name__)

# Optionele bijlage: (filename, content-bytes, mimetype). Alleen factuurmail gebruikt dit
# (de enige mail met PDF); tekst-renderers geven 'm niet terug. De renderer haalt de bytes
# zelf op in de worker - nooit door de broker/Redis (zie enqueue-contract = alleen IDs).
EmailAttachment = tuple[str, bytes, str]

# Renderer-protocol: (tenant_id, context_ids) -> (subject, html_body, plain_body, from_email),
# optioneel met een vijfde element: een EmailAttachment of None. Het 4-tuple blijft geldig
# (backwards-compatible); de renderer doet zelf de DB-lookups.
RenderResult = tuple[str, str, str, str] | tuple[str, str, str, str, "EmailAttachment | None"]
MailRenderer = Callable[[int, dict[str, int]], RenderResult]

# Productie-registry. Tests mogen extra entries injecteren via monkeypatch.
MAIL_TYPE_REGISTRY: dict[str, MailRenderer] = {}

# Optionele haak per mailsoort na een geslaagde verzending: (tenant_id, context_ids,
# message_id). Bedoeld om het verzendmoment als bewijs vast te leggen (herroeping). Moet
# idempotent zijn; een fout wordt gelogd en laat de verzending nooit falen.
NaVerzendenHaak = Callable[[int, dict[str, Any], str], None]
NA_VERZENDEN_REGISTRY: dict[str, NaVerzendenHaak] = {}


def _register_default_renderers() -> None:
    """Registreer alle productie-renderers. Aangeroepen aan het einde van de module."""
    from notifications.email_queue._renderers import (
        render_auto_recurring_order_created,
        render_auto_recurring_paused,
        render_consumer_welcome,
        render_invoice_reminder,
        render_invoice_send,
        render_new_order_bakery,
        render_order_cancelled,
        render_order_confirmation,
        render_order_confirmation_on_account,
        render_order_modified,
        render_order_payment_request,
        render_order_reminder,
        render_order_shipped,
        render_payment_failed,
        render_ready_for_pickup,
        render_receipt,
        render_recurring_closure_shifted,
        render_tenant_vacation_skip_notice,
    )
    from notifications.email_queue._renderers_gifts import (
        render_gift_forward,
        render_gift_referral,
        render_gift_signup,
        render_gift_signup_confirm,
    )
    from notifications.email_queue._renderers_recurring import (
        render_recurring_activation_done,
        render_recurring_activation_not_started,
        render_recurring_activation_reminder,
        render_recurring_extra_added,
        render_recurring_mandate_confirmed,
        render_recurring_mandate_expired,
        render_recurring_mandate_request,
        render_recurring_mandate_withdrawn,
        render_recurring_niet_ingepland_bakker,
        render_recurring_order_adjusted,
        render_recurring_order_cancelled_by_closure,
        render_recurring_schedule_changed,
        render_recurring_schedule_created,
        render_recurring_schedule_stopped,
        render_recurring_start_mislukt_bakker,
    )
    from notifications.email_queue._renderers_verzenden import render_order_ingepakt

    MAIL_TYPE_REGISTRY["ready_for_pickup"] = render_ready_for_pickup
    from notifications.email_queue._renderers_cadeaubon import render_cadeaubon
    from notifications.email_queue._renderers_recept import render_recept_download
    from notifications.email_queue._renderers_retour import (
        render_retour_aangemeld,
        render_retour_label,
        render_retour_terugbetaald,
    )

    MAIL_TYPE_REGISTRY["cadeaubon"] = render_cadeaubon
    MAIL_TYPE_REGISTRY["recept_download"] = render_recept_download
    MAIL_TYPE_REGISTRY["retour_label"] = render_retour_label
    MAIL_TYPE_REGISTRY["retour_aangemeld"] = render_retour_aangemeld
    MAIL_TYPE_REGISTRY["retour_terugbetaald"] = render_retour_terugbetaald
    MAIL_TYPE_REGISTRY["auto_recurring_order_created"] = render_auto_recurring_order_created
    MAIL_TYPE_REGISTRY["auto_recurring_paused"] = render_auto_recurring_paused
    MAIL_TYPE_REGISTRY["tenant_vacation_skip_notice"] = render_tenant_vacation_skip_notice
    MAIL_TYPE_REGISTRY["recurring_closure_shifted"] = render_recurring_closure_shifted
    MAIL_TYPE_REGISTRY["recurring_mandate_request"] = render_recurring_mandate_request
    MAIL_TYPE_REGISTRY["recurring_mandate_confirmed"] = render_recurring_mandate_confirmed
    MAIL_TYPE_REGISTRY["recurring_schedule_created"] = render_recurring_schedule_created
    MAIL_TYPE_REGISTRY["recurring_schedule_stopped"] = render_recurring_schedule_stopped
    MAIL_TYPE_REGISTRY["recurring_niet_ingepland_bakker"] = render_recurring_niet_ingepland_bakker
    MAIL_TYPE_REGISTRY["recurring_start_mislukt_bakker"] = render_recurring_start_mislukt_bakker
    from notifications.email_queue._renderers_samengevoegd import (
        MAIL_TYPE as SAMENGEVOEGD,
    )
    from notifications.email_queue._renderers_samengevoegd import (
        render_recurring_levering_samengevoegd,
    )

    MAIL_TYPE_REGISTRY[SAMENGEVOEGD] = render_recurring_levering_samengevoegd
    from notifications.email_queue._renderers_boekhouding import (
        render_boekhouding_terugles_bakker,
    )

    MAIL_TYPE_REGISTRY["boekhouding_terugles_bakker"] = render_boekhouding_terugles_bakker
    MAIL_TYPE_REGISTRY["recurring_mandate_withdrawn"] = render_recurring_mandate_withdrawn
    MAIL_TYPE_REGISTRY["recurring_mandate_expired"] = render_recurring_mandate_expired
    MAIL_TYPE_REGISTRY["recurring_extra_added"] = render_recurring_extra_added
    MAIL_TYPE_REGISTRY["recurring_order_adjusted"] = render_recurring_order_adjusted
    MAIL_TYPE_REGISTRY["recurring_schedule_changed"] = render_recurring_schedule_changed
    MAIL_TYPE_REGISTRY["recurring_activation_reminder"] = render_recurring_activation_reminder
    MAIL_TYPE_REGISTRY["recurring_activation_done"] = render_recurring_activation_done
    MAIL_TYPE_REGISTRY["recurring_activation_not_started"] = render_recurring_activation_not_started
    MAIL_TYPE_REGISTRY["recurring_order_cancelled_by_closure"] = (
        render_recurring_order_cancelled_by_closure
    )
    MAIL_TYPE_REGISTRY["order_modified"] = render_order_modified
    MAIL_TYPE_REGISTRY["order_confirmation"] = render_order_confirmation
    MAIL_TYPE_REGISTRY["order_confirmation_on_account"] = render_order_confirmation_on_account
    MAIL_TYPE_REGISTRY["order_payment_request"] = render_order_payment_request
    MAIL_TYPE_REGISTRY["payment_failed"] = render_payment_failed
    MAIL_TYPE_REGISTRY["order_shipped"] = render_order_shipped
    MAIL_TYPE_REGISTRY["order_ingepakt"] = render_order_ingepakt
    MAIL_TYPE_REGISTRY["order_cancelled"] = render_order_cancelled
    MAIL_TYPE_REGISTRY["bakery_new_order"] = render_new_order_bakery
    MAIL_TYPE_REGISTRY["kassa_receipt"] = render_receipt
    MAIL_TYPE_REGISTRY["consumer_welcome"] = render_consumer_welcome
    MAIL_TYPE_REGISTRY["invoice_send"] = render_invoice_send
    MAIL_TYPE_REGISTRY["invoice_reminder"] = render_invoice_reminder
    MAIL_TYPE_REGISTRY["order_reminder"] = render_order_reminder
    MAIL_TYPE_REGISTRY["gift_signup"] = render_gift_signup
    MAIL_TYPE_REGISTRY["gift_signup_confirm"] = render_gift_signup_confirm
    MAIL_TYPE_REGISTRY["gift_referral"] = render_gift_referral
    MAIL_TYPE_REGISTRY["gift_forward"] = render_gift_forward
    from notifications.email_queue._renderers_newsletter import (
        bewaar_welkom_verstuurd,
        render_newsletter_latest,
    )

    MAIL_TYPE_REGISTRY["newsletter_latest"] = render_newsletter_latest
    NA_VERZENDEN_REGISTRY["newsletter_latest"] = bewaar_welkom_verstuurd
    from notifications.email_queue._renderers_herroeping import (
        bewaar_bakker_gemeld,
        bewaar_bevestiging_verstuurd,
        render_herroeping_bakker,
        render_herroeping_ontvangen,
    )

    MAIL_TYPE_REGISTRY["herroeping_ontvangen"] = render_herroeping_ontvangen
    NA_VERZENDEN_REGISTRY["herroeping_ontvangen"] = bewaar_bevestiging_verstuurd
    MAIL_TYPE_REGISTRY["herroeping_bakker"] = render_herroeping_bakker
    NA_VERZENDEN_REGISTRY["herroeping_bakker"] = bewaar_bakker_gemeld

    from notifications.email_queue._renderers_staff import render_staff_password_forgot

    MAIL_TYPE_REGISTRY["staff_password_forgot"] = render_staff_password_forgot


def _na_verzenden(
    tenant_id: int, mail_type: str, context_ids: dict[str, Any], message_id: str
) -> None:
    """Draai de optionele haak van deze mailsoort; een fout wordt gelogd, nooit doorgegeven."""
    haak = NA_VERZENDEN_REGISTRY.get(mail_type)
    if haak is None:
        return
    try:
        haak(tenant_id, context_ids, message_id)
    except Exception:
        logger.exception(
            "email_queue_na_verzenden_fout",
            tenant_id=tenant_id,
            mail_type=mail_type,
            message_id=message_id,
        )


_REDIS_IDEMPOTENCY_TTL = 86400  # 24u
# Rate-limit-statussen: Mailgun gebruikt het non-standaard 420, Postmark en de
# meeste providers het standaard 429. Beide -> dezelfde RateLimit-bucket.
_RATE_LIMIT_STATUS = {420, 429}

# Mailgun verpakt bij een 420-rate-limit het exacte cooldown-moment in de
# foutbody, bv. "...try again after Sat, 23 May 2026 04:44:48 UTC". We lezen
# dat tijdstip uit en wachten er exact op, in plaats van blind exponentieel te
# gokken (en zo de cooldown-window te missen). De datum is een RFC-2822 / HTTP-
# date; `parsedate_to_datetime` parst ook de "UTC"-suffix tz-aware.
_RETRY_AFTER_RE = re.compile(r"try again after\s+(.+?)(?:[\"'}\n]|$)", re.IGNORECASE)
_RETRY_AFTER_MARGIN_SEC = 2.0  # marge boven Mailgun's tijdstip (klok-skew)
_RETRY_AFTER_MAX_SEC = 900.0  # cap: nooit langer dan 15 min op één mail wachten


def _classify_mail_error(exc: AnymailRequestsAPIError) -> type[MailError]:
    """Map een provider HTTP-status naar exception-type voor Celery autoretry.

    Provider-neutraal (Mailgun + Postmark): rate-limit (420/429) en 5xx retryen,
    overige 4xx (incl. Postmark 422 invalid-data) en een ontbrekende status zijn
    permanent — fail-closed, niet eindeloos retryen op een onbekende fout.
    """
    status = exc.status_code
    if status in _RATE_LIMIT_STATUS:
        return MailRateLimit
    if status is not None and 500 <= status < 600:
        return MailTransient
    return MailPermanent


def _parse_retry_after_seconds(message: str, now: datetime | None = None) -> float | None:
    """Pluk het 'try again after <tijdstip>' uit een Mailgun-foutbody.

    Returns het aantal seconden vanaf nu tot dat tijdstip (>= 0), of None als
    de boodschap de zin niet bevat of de datum niet tz-aware te parsen is. Bij
    None valt de caller terug op de standaard exponential backoff.
    """
    match = _RETRY_AFTER_RE.search(message)
    if match is None:
        return None
    try:
        target = parsedate_to_datetime(match.group(1).strip())
    except (ValueError, TypeError):
        return None
    if target.tzinfo is None:
        # Zonder timezone is de delta-berekening dubbelzinnig: bail naar fallback.
        return None
    current = now or timezone.now()
    return max(0.0, (target - current).total_seconds())


def _idempotency_key(tenant_id: int, idempotency_key: str) -> str:
    """Bouw de volledige Redis-sleutel met tenant-prefix voor multi-tenant isolatie."""
    return f"emqueue:idemp:{tenant_id}:{idempotency_key}"


def _claim_idempotency(redis_key: str, task_id: str) -> bool:
    """Probeer de idempotency-sleutel te claimen.

    Returns True als deze task de sleutel mag verwerken (eerste claim, of
    self-retry van dezelfde task_id). False als een ANDERE caller de sleutel
    al heeft; in dat geval moet de task skippen.
    """
    redis_client = get_redis()
    pending_value = f"pending:{task_id}"
    claimed = redis_client.set(redis_key, pending_value, ex=_REDIS_IDEMPOTENCY_TTL, nx=True)
    if claimed:
        return True

    existing = redis_client.get(redis_key)
    if existing is None:
        return True
    existing_str = existing.decode() if isinstance(existing, bytes) else str(existing)
    return existing_str == pending_value


def _mark_sent(redis_key: str, message_id: str) -> None:
    """Markeer de idempotency-sleutel als verzonden, vervangt 'pending:'."""
    get_redis().set(redis_key, f"sent:{message_id}", ex=_REDIS_IDEMPOTENCY_TTL)


def clear_idempotency_claim(tenant_id: int, idempotency_key: str) -> None:
    """Wis de idempotency-claim zodat een re-enqueue (resend) niet stil skipt.

    Een terminaal gefaalde task laat `pending:{oud_task_id}` staan (24u TTL).
    Zonder wissen ziet `_claim_idempotency` op het nieuwe task-id een andere
    caller en slaat de mail over. Een dead-letter betekent dat de mail NIET
    uitging (sleutel is `pending:` of weg, nooit `sent:`), dus wissen is veilig.
    Gebruikt door de dead-letter-resend (COMMIT_5a).
    """
    get_redis().delete(_idempotency_key(tenant_id, idempotency_key))


def _prepare_inline_logo(
    html_body: str,
    tenant: Tenant | None,
    attachment: EmailAttachment | None,
) -> tuple[str, MIMEImage | None]:
    """Houd het bestaande PDF-pad vrij van een extra MIME-laag."""
    if attachment is not None:
        return html_body, None
    return _inline_email_logo(html_body, tenant)


def _reenqueue_for_pacing(task: Task, wait: float, reenqueue_kwargs: dict[str, Any]) -> None:
    """Pacen bij rate-limit = re-enqueue na `wait` sec, GEEN failure-retry.

    De mail wordt nooit gedropt: bij een lege token-bucket wacht hij in de buffer
    i.p.v. te verdwijnen (zichtbaarheid van een achterstand = queue-diepte, niet de
    dead-letter; pacen is geen fout). `countdown=wait` (>0) voorkomt een tight loop.

    - **Prod**: een NIEUWE task (`apply_async`, eigen `retries=0`) i.p.v. `self.retry`,
      zodat de Mailgun-autoretry (max 8) per echte verzendpoging vol blijft -
      rate-limit-wachten verbruikt dat budget niet.
    - **Eager (dev/test)**: er is geen echte broker; een inline self-re-enqueue zou
      oneindig recursen. Daar geven we het pacing-signaal via `self.retry` (de
      teller-conflatie is moot zonder echte verzending).
    """
    if task.request.is_eager:
        raise task.retry(countdown=wait, max_retries=None)
    send_email_task.apply_async(kwargs=reenqueue_kwargs, countdown=wait)


# Volgorde van de positionele task-args, voor het vangnet als de task ooit
# positioneel wordt aangeroepen i.p.v. via enqueue() (dat altijd kwargs gebruikt).
_TASK_PARAM_ORDER = (
    "tenant_id",
    "mail_type",
    "recipient",
    "context_ids",
    "idempotency_key",
    "mail_classification",
    "newsletter_consent_id",
)


def _failed_email_fields(args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
    """Reconstrueer de mail-velden uit de oorspronkelijke task-aanroep (args of kwargs)."""
    fields: dict[str, Any] = dict(zip(_TASK_PARAM_ORDER, args, strict=False))
    fields.update({k: v for k, v in kwargs.items() if k in _TASK_PARAM_ORDER})
    if fields.get("mail_classification") == "broadcast":
        fields["context_ids"] = {
            **fields.get("context_ids", {}),
            "broadcast": 1,
            "newsletter_consent_id": fields.get("newsletter_consent_id"),
        }
    return fields


class _MailQueueTask(Task):  # type: ignore[misc]
    """Task-base met een terminale-fout-vangnet (COMMIT_2): de garantie.

    Celery roept ``on_failure`` exact één keer aan zodra de task definitief faalt:
    na uitgeputte retries (autoretry óf de expliciete rate-limit-retry) én bij elke
    niet-geretryde exceptie (render-fout, Redis-uitval, ``MailPermanent``). Een
    ``Retry`` is géén failure en triggert dit niet. Zo verdwijnt geen queue-mail meer
    geruisloos: hij landt in de dead-letter (idempotent) + een stil alarm (keuze 3a).

    Exception-agnostisch met opzet: het vangnet vraagt nooit *welke* fout het was,
    alleen *dat* de mail niet uitging.
    """

    def on_failure(
        self,
        exc: Exception,
        task_id: str,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        einfo: Any,
    ) -> None:
        # Lazy import: houdt de module-import-surface klein en vermijdt een
        # toekomstige cyclus als alerts/notifications naar elkaar gaan wijzen.
        from alerts.services import AlertService
        from notifications.email_queue.dead_letter import record_failed_email
        from notifications.models import FailedOutboundEmail

        fields = _failed_email_fields(args, kwargs)
        tenant_id = fields.get("tenant_id")
        idempotency_key = fields.get("idempotency_key")
        if not tenant_id or not idempotency_key:
            # Zonder deze twee kan de capture niet idempotent landen; loud loggen
            # i.p.v. een halve rij of een crash in de failure-handler zelf.
            logger.error(
                "email_queue_dead_letter_missing_keys",
                task_id=task_id,
                tenant_id=tenant_id,
                failure=type(exc).__name__,
            )
            return

        tenant = Tenant.objects.filter(pk=tenant_id).first()
        if tenant is None:
            # Tenant verwijderd na enqueue: niets om in een dead-letter te tonen.
            logger.error(
                "email_queue_dead_letter_tenant_gone",
                task_id=task_id,
                tenant_id=tenant_id,
                failure=type(exc).__name__,
            )
            return

        record_failed_email(
            tenant_id=tenant_id,
            mail_type=fields.get("mail_type", ""),
            recipient=fields.get("recipient", ""),
            context_ids=fields.get("context_ids", {}),
            idempotency_key=idempotency_key,
            failure_reason=f"{type(exc).__name__}: {exc}",
        )
        unresolved = (
            FailedOutboundEmail.objects.for_tenant(tenant).filter(resolved_at__isnull=True).count()
        )
        AlertService.create_or_update_mail_dead_letter_alert(tenant, count=unresolved)

        # Boven de drempel = echte storing -> directe operator-melding (gethrottled,
        # COMMIT_6). Onder de drempel blijft het stil (in-app Alert + digest, 3a).
        threshold = int(getattr(settings, "MAIL_DEAD_LETTER_ALERT_THRESHOLD", 10))
        if unresolved >= threshold:
            from notifications.email_queue.alerts import send_dead_letter_threshold_alert

            send_dead_letter_threshold_alert(tenant_id, unresolved)

        logger.error(
            "email_queue_dead_letter_captured",
            task_id=task_id,
            tenant_id=tenant_id,
            mail_type=fields.get("mail_type", ""),
            recipient=fields.get("recipient", ""),
            failure=type(exc).__name__,
        )


def _prepare_message(
    renderer: MailRenderer,
    tenant_id: int,
    mail_type: str,
    recipient: str,
    context_ids: dict[str, Any],
) -> EmailMultiAlternatives:
    """Bestaande rendering, bijlagen en tenanttransport voor alle queue-mails."""
    try:
        # Onderwerp, HTML en platte tekst in de vastgelegde eventtaal (COMMIT_68).
        with render_in_mail_language(tenant_id, context_ids, recipient):
            rendered = renderer(tenant_id, context_ids)
    except MailContextInvalid as exc:
        raise MailPermanent(f"{mail_type}: {exc}") from exc
    if len(rendered) == 5:
        subject, html_body, plain_body, from_email, attachment = rendered
    else:
        subject, html_body, plain_body, from_email = rendered
        attachment = None

    try:
        tenant = Tenant.objects.get(pk=tenant_id)
    except Tenant.DoesNotExist:
        # Tenant verwijderd na enqueue: fall back op globale routing/connection.
        logger.warning("email_queue_tenant_not_found", tenant_id=tenant_id)
        tenant = None

    html_body, inline_logo = _prepare_inline_logo(html_body, tenant, attachment)

    msg = EmailMultiAlternatives(
        subject=subject,
        body=plain_body,
        from_email=from_email,
        to=[recipient],
    )
    _apply_tracking(msg, mail_type)
    msg.attach_alternative(html_body, "text/html")

    # Provider-agnostische tracking-metadata (zie services.send_email). Anymail
    # vertaalt dit naar provider-eigen custom data; bij Mailgun komt het terug als
    # user-variables waarop de webhook een queue-mail terugmapt naar tenant/order/
    # type (C7.0, fundering voor C7).
    msg.metadata = {  # type: ignore[attr-defined]
        "tenant_id": str(tenant_id),
        "email_type": mail_type,
        "order_id": str(context_ids.get("order_id") or ""),
        "invoice_id": str(context_ids.get("invoice_id") or ""),
    }
    if context_ids.get(CONTEXT_REF_KEY):
        # Stabiele context-ID voor de webhook (COMMIT_70); oude payloads houden de oude vorm.
        msg.metadata[CONTEXT_REF_FIELD] = str(context_ids[CONTEXT_REF_KEY])  # type: ignore[attr-defined]
    msg.tags = [mail_type] if mail_type else []  # type: ignore[attr-defined]

    # Provider-agnostische tenant-routing + per-tenant connection. Zonder routing
    # stuurt anymail via de globale sender-domain met DKIM/SPF mismatch (DMARC-fail)
    # en phishing-flags bij strikte ontvangers (SimpleLogin, Proton).
    apply_routing(msg, tenant)
    msg.connection = connection_for(tenant)

    if inline_logo is not None:
        msg.mixed_subtype = "related"
        msg.attach(inline_logo)
    if attachment is not None:
        msg.attach(*attachment)
    return msg


def _gift_routine_suppressed(tenant_id: int, mail_type: str, context_ids: dict[str, Any]) -> bool:
    """Laatste cadeautoets vlak vóór verzending, ook bij retry en oude queue-items.

    Een routinemail (``GIFT_SUPPRESSED_MAIL_TYPES``) voor een cadeauorder gaat
    niet uit, ook als hij vóór de binding of vóór deze regel al in de queue stond.
    De order komt uit de vertrouwde payload; een routinemail zonder geldig
    ``order_id`` is fail-closed (``MailPermanent``, dead-letter, geen mail).
    Andere mailtypes: False zonder query.
    """
    from gifts.services.mail_policy import GIFT_SUPPRESSED_MAIL_TYPES, gift_suppresses_mail

    if mail_type not in GIFT_SUPPRESSED_MAIL_TYPES:
        return False
    order_id = context_ids.get("order_id")
    if not isinstance(order_id, int) or isinstance(order_id, bool):
        raise MailPermanent(f"{mail_type}: geen geldig order_id in de queue-context")
    return gift_suppresses_mail(tenant_id, order_id, mail_type)


def _deliver_message(
    renderer: MailRenderer,
    tenant_id: int,
    mail_type: str,
    recipient: str,
    context_ids: dict[str, Any],
    mail_classification: str = "transactional",
    newsletter_consent_id: int | None = None,
) -> EmailMultiAlternatives | None:
    """Render cadeaucontent onder dezelfde lock en actuele vrijgave als de send.

    None = bewust niets verstuurd (cadeaubeleid of al verzonden cadeaumail).
    """
    from gifts.services.forward_mail import gift_forward_guard
    from gifts.services.mail_dispatch import gift_delivery_guard

    if _gift_routine_suppressed(tenant_id, mail_type, context_ids):
        logger.info(
            "email_queue_gift_routine_suppressed",
            tenant_id=tenant_id,
            mail_type=mail_type,
            order_id=context_ids.get("order_id"),
        )
        return None

    guard: AbstractContextManager[dict[str, str] | None] = nullcontext({})
    if mail_type in {"gift_signup", "gift_signup_confirm", "gift_referral"}:
        guard = gift_delivery_guard(tenant_id, context_ids, recipient, mail_type=mail_type)
    elif mail_type == "gift_forward":
        guard = gift_forward_guard(tenant_id, context_ids, recipient)
    with guard as gift_route:
        if gift_route is None:
            return None
        msg = _prepare_message(renderer, tenant_id, mail_type, recipient, context_ids)
        from notifications.services.broadcast import record_broadcast_delivery

        tenant = Tenant.objects.filter(pk=tenant_id).first()
        if gift_route:
            from gifts.models import GiftDelivery

            delivery = GiftDelivery.objects.get(tenant=tenant, pk=context_ids["delivery_id"])
            apply_routing(
                msg,
                tenant,
                classification=gift_route["classification"],
                gift_grant_id=delivery.grant_id,
            )
        elif mail_classification != "transactional":
            apply_routing(
                msg, tenant, classification=mail_classification, consent_id=newsletter_consent_id
            )
        msg.send()
        record_broadcast_delivery(msg, tenant)
        return msg


@shared_task(  # type: ignore[untyped-decorator]
    bind=True,
    base=_MailQueueTask,
    name="notifications.email_queue.send_email_task",
    autoretry_for=(MailRateLimit, MailTransient),
    retry_backoff=True,
    retry_backoff_max=600,
    retry_jitter=True,
    max_retries=8,
)
def send_email_task(
    self: Task,
    tenant_id: int,
    mail_type: str,
    recipient: str,
    context_ids: dict[str, Any],
    idempotency_key: str,
    mail_classification: str = "transactional",
    newsletter_consent_id: int | None = None,
) -> None:
    """Render en verstuur één email; idempotent, rate-limited en retry-veilig."""
    # Rate-limit checks vooraan: bespaart idempotency-write bij pacen.
    # Bij een lege bucket pacet de mail (re-enqueue met countdown) i.p.v. te
    # droppen - de overloop wacht in de buffer. Zie `_reenqueue_for_pacing`.
    rate_tenant = float(getattr(settings, "EMAIL_RATE_LIMIT_PER_TENANT_PER_SEC", 0.5))
    rate_global = float(getattr(settings, "EMAIL_RATE_LIMIT_GLOBAL_PER_SEC", 1.5))
    if mail_classification == "broadcast":
        context_ids = {
            **context_ids,
            "broadcast": 1,
            "newsletter_consent_id": newsletter_consent_id,
        }
    if context_ids.get("broadcast") == 1:
        mail_classification = "broadcast"
        newsletter_consent_id = context_ids.get("newsletter_consent_id")
    reenqueue_kwargs = {
        "tenant_id": tenant_id,
        "mail_type": mail_type,
        "recipient": recipient,
        "context_ids": context_ids,
        "idempotency_key": idempotency_key,
    }

    if mail_classification != "transactional":
        reenqueue_kwargs.update(
            mail_classification=mail_classification, newsletter_consent_id=newsletter_consent_id
        )

    ok, wait = acquire_rate_token(f"tenant:{tenant_id}", rate_tenant)
    if not ok:
        _reenqueue_for_pacing(self, wait, reenqueue_kwargs)
        return

    ok, wait = acquire_rate_token("global", rate_global)
    if not ok:
        _reenqueue_for_pacing(self, wait, reenqueue_kwargs)
        return

    redis_key = _idempotency_key(tenant_id, idempotency_key)

    if not _claim_idempotency(redis_key, self.request.id):
        logger.warning(
            "email_queue_idempotency_skip",
            redis_key=redis_key,
            tenant_id=tenant_id,
            mail_type=mail_type,
        )
        return

    renderer = MAIL_TYPE_REGISTRY.get(mail_type)
    if renderer is None:
        # Defense-in-depth: enqueue() valideert al, maar tasks kunnen ook via
        # andere wegen in de broker komen (replay, debugger). Fail-closed.
        raise MailPermanent(f"Unknown mail_type: {mail_type}")

    try:
        msg = _deliver_message(
            renderer,
            tenant_id,
            mail_type,
            recipient,
            context_ids,
            mail_classification,
            newsletter_consent_id,
        )
        if msg is None:
            return
    except AnymailRequestsAPIError as exc:
        exc_type = _classify_mail_error(exc)
        # Provider-alerts: alleen bij provider infra/config-issues, niet bij
        # tenant-data-issues (400/422). Throttle 1u per status-code.
        if is_provider_alert_worthy(exc.status_code):
            send_provider_alert(
                status_code=exc.status_code or 0,
                tenant_id=tenant_id,
                mail_type=mail_type,
                recipient=recipient,
                message=str(exc),
            )
        # Honoreer Mailgun's expliciete cooldown-tijdstip indien aanwezig: één
        # gerichte retry op het juiste moment i.p.v. blind exponentieel gokken.
        if exc_type is MailRateLimit:
            retry_after = _parse_retry_after_seconds(str(exc))
            if retry_after is not None:
                countdown = min(retry_after + _RETRY_AFTER_MARGIN_SEC, _RETRY_AFTER_MAX_SEC)
                logger.warning(
                    "email_queue_rate_limited_retry_after",
                    tenant_id=tenant_id,
                    mail_type=mail_type,
                    recipient=recipient,
                    countdown=countdown,
                )
                raise self.retry(countdown=countdown, exc=exc) from exc
        if exc_type is MailPermanent:
            logger.error(
                "email_queue_permanent_failure",
                tenant_id=tenant_id,
                mail_type=mail_type,
                recipient=recipient,
                status_code=exc.status_code,
            )
        raise exc_type(str(exc)) from exc

    message_id = ""
    anymail_status = getattr(msg, "anymail_status", None)
    if anymail_status is not None:
        message_id = getattr(anymail_status, "message_id", "") or ""

    _mark_sent(redis_key, message_id)
    logger.info(
        "email_queue_sent",
        tenant_id=tenant_id,
        mail_type=mail_type,
        recipient=recipient,
        message_id=message_id,
    )
    _na_verzenden(tenant_id, mail_type, context_ids, message_id)


_register_default_renderers()
