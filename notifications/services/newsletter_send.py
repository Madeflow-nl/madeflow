"""Nieuwsbrief versturen met per ontvanger de eigen afmeldlink (`send_newsletter`).

docs/features/afmelden-een-klik.md. Vervangt de losse scripts per mailing. Dry-run tenzij
`send=True`; idempotent per tenant + tag + adres via `NewsletterSend`.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from email.mime.image import MIMEImage
from email.utils import parseaddr
from pathlib import Path

from anymail.exceptions import AnymailError, AnymailRecipientsRefused
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.core.validators import validate_email

from core.models import Tenant
from core.services.activity_log import log_activity
from customers.models import NewsletterConsent
from customers.services.newsletter_links import make_mailbox_unsubscribe_url
from notifications.exceptions import MailPermanent
from notifications.models import NewsletterSend
from notifications.services.broadcast import (
    broadcast_route,
    prepare_list_broadcast,
    record_broadcast_delivery,
)
from notifications.services.broadcast_suppression import (
    fetch_broadcast_suppressions,
    stream_unsubscribe_handling,
)

PLACEHOLDERS = ("{{{ pm:unsubscribe }}}", "{{ afmeldlink }}")
MAX_INLINE_BYTES = 10 * 1024 * 1024
MAX_CONSECUTIVE_FAILURES = 3
AUDIENCES = ("bevestigd",)


class NewsletterSendError(ValueError):
    """Fail-closed: niet (verder) versturen."""


@dataclass(frozen=True)
class InlineImage:
    cid: str
    filename: str
    data: bytes


@dataclass(frozen=True)
class NewsletterContent:
    subject: str
    html: str
    text: str
    inline: tuple[InlineImage, ...] = ()


@dataclass(frozen=True)
class Outcome:
    email: str
    status: str
    reason: str = ""
    message_id: str = ""


def load_newsletter_content(
    *, subject: str, html_path: Path, text_path: Path, inline: Iterable[str] = ()
) -> NewsletterContent:
    """Lees HTML, tekst en inline-plaatjes (`pad:cid`); plaatshouder verplicht in beide."""
    if not subject.strip():
        raise NewsletterSendError("Onderwerp ontbreekt.")
    html = html_path.read_text(encoding="utf-8")
    text = text_path.read_text(encoding="utf-8")
    for label, body in (("HTML", html), ("tekst", text)):
        if not any(placeholder in body for placeholder in PLACEHOLDERS):
            raise NewsletterSendError(
                f"De {label} mist de afmeldlink-plaatshouder ({' of '.join(PLACEHOLDERS)})."
            )
    images = []
    for spec in inline:
        path, _, cid = spec.rpartition(":")
        if not path or not cid or f"cid:{cid}" not in html:
            raise NewsletterSendError(f"--inline {spec!r}: verwacht PAD:CID dat in de HTML staat.")
        data = Path(path).read_bytes()
        if len(data) > MAX_INLINE_BYTES:
            raise NewsletterSendError(f"{path} is groter dan 10 MB.")
        images.append(InlineImage(cid, Path(path).name, data))
    return NewsletterContent(subject.strip(), html, text, tuple(images))


def read_recipients(path: Path) -> list[str]:
    """Eén adres per regel; lege regels en `#`-regels tellen niet."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line.strip().lower() for line in lines if line.strip() and not line.startswith("#")]


def audience_recipients(tenant: Tenant, audience: str) -> list[str]:
    if audience not in AUDIENCES:
        raise NewsletterSendError(f"Onbekende doelgroep {audience!r}; kies uit {AUDIENCES}.")
    return list(
        NewsletterConsent.objects.filter(tenant=tenant, status="confirmed")
        .order_by("pk")
        .values_list("email", flat=True)
    )


def _personalize(content: NewsletterContent, url: str) -> tuple[str, str]:
    html, text = content.html, content.text
    for placeholder in PLACEHOLDERS:
        html, text = html.replace(placeholder, url), text.replace(placeholder, url)
    if any(mark in html or mark in text for mark in ("pm:unsubscribe", "{{ afmeldlink }}")):
        raise NewsletterSendError("Er bleef een afmeldplaatshouder staan.")
    return html, text


def _build_message(
    content: NewsletterContent, *, recipient: str, from_email: str, url: str
) -> EmailMultiAlternatives:
    html, text = _personalize(content, url)
    msg = EmailMultiAlternatives(content.subject, text, from_email, [recipient])
    msg.attach_alternative(html, "text/html")
    if content.inline:
        msg.mixed_subtype = "related"
    for image in content.inline:
        part = MIMEImage(image.data)
        part.add_header("Content-ID", f"<{image.cid}>")
        part.add_header("Content-Disposition", "inline", filename=image.filename)
        msg.attach(part)
    return msg


def _skip_reason(email: str, unsubscribed: set[str], suppressed: set[str]) -> str:
    try:
        validate_email(email)
    except ValidationError:
        return "ongeldig adres"
    if email in unsubscribed:
        return "afgemeld"
    if email in suppressed:
        return "suppressie bij Postmark"
    return ""


def _claim(tenant: Tenant, tag: str, email: str) -> bool:
    """Leg `bezig` vast vóór de providercall; alleen nieuw, overgeslagen of mislukt mag."""
    row, created = NewsletterSend.objects.get_or_create(
        tenant=tenant, tag=tag, email=email, defaults={"status": NewsletterSend.Status.BEZIG}
    )
    if created:
        return True
    retryable = (NewsletterSend.Status.OVERGESLAGEN, NewsletterSend.Status.MISLUKT)
    return bool(
        NewsletterSend.objects.filter(tenant=tenant, pk=row.pk, status__in=retryable).update(
            status=NewsletterSend.Status.BEZIG, reason=""
        )
    )


def _record(tenant: Tenant, tag: str, outcome: Outcome) -> None:
    NewsletterSend.objects.update_or_create(
        tenant=tenant,
        tag=tag,
        email=outcome.email,
        defaults={
            "status": outcome.status,
            "reason": outcome.reason[:255],
            "provider_message_id": outcome.message_id,
        },
    )


def _deliver(tenant: Tenant, msg: EmailMultiAlternatives, *, url: str, tag: str) -> Outcome:
    from notifications.services.provider import connection_for

    email = msg.to[0]
    try:
        prepare_list_broadcast(msg, tenant, unsubscribe_url=url, tag=tag)
        msg.connection = connection_for(tenant)
        msg.send()
    except AnymailRecipientsRefused:
        return Outcome(email, NewsletterSend.Status.OVERGESLAGEN, "geweigerd door Postmark")
    except (AnymailError, MailPermanent, OSError) as exc:
        return Outcome(email, NewsletterSend.Status.MISLUKT, str(exc) or type(exc).__name__)
    record_broadcast_delivery(msg, tenant)
    message_id = getattr(getattr(msg, "anymail_status", None), "message_id", None)
    return Outcome(email, NewsletterSend.Status.VERSTUURD, message_id=str(message_id or ""))


def _attempt(
    tenant: Tenant, content: NewsletterContent, email: str, *, tag: str, from_email: str
) -> Outcome:
    if not _claim(tenant, tag, email):
        return Outcome(email, "onzeker", "al door een andere run opgepakt")
    url = make_mailbox_unsubscribe_url(tenant, email)
    msg = _build_message(content, recipient=email, from_email=from_email, url=url)
    outcome = _deliver(tenant, msg, url=url, tag=tag)
    _record(tenant, tag, outcome)
    return outcome


def _provider_state(tenant: Tenant, *, send: bool, report: Callable[[str], None]) -> set[str]:
    """Bij --send: stream moet op Custom staan en de suppressielijst moet lukken."""
    try:
        mode = stream_unsubscribe_handling(tenant)
    except MailPermanent as exc:
        if send:
            raise NewsletterSendError(str(exc)) from None
        mode = "onbekend"
    report(f"Afmeldstand van de stream bij Postmark: {mode}")
    if send and mode != "Custom":
        raise NewsletterSendError(
            "De stream staat niet op 'Custom'. Dan plakt Postmark zelf een Engelse "
            "afmeldlink onder de mail. Zet de stream eerst om bij Postmark, daarna versturen."
        )
    try:
        return fetch_broadcast_suppressions(tenant)
    except MailPermanent as exc:
        if send:
            raise NewsletterSendError(str(exc)) from None
        report("Suppressielijst niet opgehaald; dry-run gaat door zonder.")
        return set()


def send_newsletter(
    tenant: Tenant,
    content: NewsletterContent,
    recipients: Iterable[str],
    *,
    tag: str,
    from_email: str,
    send: bool = False,
    limit: int | None = None,
    pause: float = 0.5,
    report: Callable[[str], None] = print,
) -> Counter[str]:
    """Verstuur (of toon bij dry-run) de nieuwsbrief per ontvanger met eigen afmeldlink."""
    if not tag.strip() or len(tag) > 64:
        raise NewsletterSendError("--tag is verplicht (hooguit 64 tekens).")
    try:
        broadcast_route(tenant)
    except MailPermanent as exc:
        raise NewsletterSendError(str(exc)) from None
    sender_domain = parseaddr(from_email)[1].rpartition("@")[2].lower()
    if sender_domain != tenant.sender_domain.removeprefix("mg.").lower():
        raise NewsletterSendError(
            f"De afzender moet op {tenant.sender_domain.removeprefix('mg.')} staan "
            "(verzenddomein van de bakkerij)."
        )
    suppressed = _provider_state(tenant, send=send, report=report)
    unsubscribed = set(
        NewsletterConsent.objects.filter(tenant=tenant, status="unsubscribed").values_list(
            "email", flat=True
        )
    )
    done = {
        row.email: row.status
        for row in NewsletterSend.objects.filter(tenant=tenant, tag=tag).only("email", "status")
    }
    totals: Counter[str] = Counter()
    attempts = failures = 0
    for email in dict.fromkeys(address.strip().lower() for address in recipients):
        prior = done.get(email)
        reason = _skip_reason(email, unsubscribed, suppressed)
        if prior == NewsletterSend.Status.VERSTUURD:
            outcome = Outcome(email, "al verstuurd")
        elif prior == NewsletterSend.Status.BEZIG:
            outcome = Outcome(email, "onzeker", "bleef op bezig staan; controleer in Postmark")
        elif reason:
            outcome = Outcome(email, NewsletterSend.Status.OVERGESLAGEN, reason)
            if send:
                _record(tenant, tag, outcome)
        elif limit is not None and attempts >= limit:
            break
        else:
            attempts += 1
            outcome = (
                _attempt(tenant, content, email, tag=tag, from_email=from_email)
                if send
                else Outcome(email, "zou versturen")
            )
        totals[outcome.status] += 1
        report(f"{outcome.status:<14} {email} {outcome.reason} {outcome.message_id}".rstrip())
        failures = failures + 1 if outcome.status == NewsletterSend.Status.MISLUKT else 0
        if failures >= MAX_CONSECUTIVE_FAILURES:
            raise NewsletterSendError(f"{failures} keer achter elkaar mislukt; gestopt.")
        if outcome.status == NewsletterSend.Status.VERSTUURD and pause > 0:
            time.sleep(pause)
    if send:
        log_activity(
            tenant=tenant,
            actor=None,
            action="newsletter_sent",
            target_type="newsletter",
            target_id=None,
            changes={"tag": tag, "totals": dict(totals)},
        )
    return totals
