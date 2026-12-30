"""Supportvraag-service: mail naar MadeFlow-support + bevestigingskopie.

De support-modal in de backoffice-sidebar stuurt de vraag hierheen.
Twee mails: de vraag naar PLATFORM_SUPPORT_EMAIL (reply-to = de bakker,
zodat support direct kan beantwoorden) en een bevestigingskopie naar de
bakker zelf (reply-to = support, zodat een reactie met bijv. een
screenshot in hetzelfde draadje belandt).

De interne mail bevat een plak-klaar context-snapshot (wie/waar/wanneer
plus de recente activiteit van die tenant) zodat support direct kan
debuggen zonder eerst te hoeven zoeken.
"""

from __future__ import annotations

import json
from email.utils import formataddr
from pathlib import Path
from typing import TYPE_CHECKING

from core.logging import get_logger
from core.services.platform_contact import platform_contact

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from core.models import Tenant

logger = get_logger(__name__)

_SNAPSHOT_WINDOW_HOURS = 48
_SNAPSHOT_MAX_ENTRIES = 20
_SNAPSHOT_CHANGES_MAX_CHARS = 200
# Geld-aansluiting (fase 5): kort en begrensd, het is een snapshot geen rapport.
_RECON_MAX_PAYOUTS = 5
_RECON_MAX_ALERTS = 3


def _compact_changes(changes: object) -> str:
    """JSON-delta compact op een regel, afgekapt zodat de mail leesbaar blijft."""
    if not changes:
        return ""
    text = json.dumps(changes, ensure_ascii=False, default=str)
    if len(text) > _SNAPSHOT_CHANGES_MAX_CHARS:
        text = text[:_SNAPSHOT_CHANGES_MAX_CHARS] + "..."
    return text


def _read_version() -> str:
    try:
        return (Path(__file__).resolve().parents[2] / "VERSION").read_text().strip()
    except OSError:
        return "onbekend"


def _reconciliatie_lines(tenant: Tenant) -> list[str]:
    """Geld-aansluiting-sectie voor het snapshot: open onverklaarde payouts + meldingen.

    Bewust kort en begrensd (2 bounded queries, tenant-gescoped). Lege lijst als er
    niets open staat, zodat een bakker zonder problemen geen ruis in de mail krijgt.
    """
    from django.utils import timezone

    from alerts.models import Alert
    from payments.models import MolliePayout

    lines: list[str] = []
    payouts = (
        MolliePayout.objects.for_tenant(tenant)
        .filter(reconciliation_status=MolliePayout.RECON_ONVERKLAARD)
        .order_by("-settled_at")[:_RECON_MAX_PAYOUTS]
    )
    for payout in payouts:
        datum = (
            f"{timezone.localtime(payout.settled_at):%d-%m-%Y}" if payout.settled_at else "onbekend"
        )
        verschil = f"{abs(payout.unexplained_amount):.2f}".replace(".", ",")
        lines.append(f"- Onverklaarde uitbetaling {datum}: verschil EUR {verschil}")

    alerts = Alert.objects.filter(
        tenant=tenant,
        alert_type__in=["accounting_drift_detected", "payout_mismatch"],
        is_read=False,
    ).order_by("-created_at")[:_RECON_MAX_ALERTS]
    for alert in alerts:
        datum = f"{timezone.localtime(alert.created_at):%d-%m}"
        lines.append(f"- Open melding ({datum}): {alert.title}")

    if not lines:
        return []
    return ["Geld-aansluiting (open punten):", *lines, ""]


def _dead_letter_lines(tenant: Tenant) -> list[str]:
    """Niet-verzonden-mail-regel voor het snapshot (pre-send dead-letters, COMMIT_6).

    Tenant-gescoped, 1 bounded query. Lege lijst als er niets open staat, zodat een
    bakker zonder problemen geen ruis krijgt.
    """
    from notifications.models import FailedOutboundEmail

    open_count = (
        FailedOutboundEmail.objects.for_tenant(tenant).filter(resolved_at__isnull=True).count()
    )
    if open_count == 0:
        return []
    noun = "mail" if open_count == 1 else "mails"
    return [
        f"Niet-verzonden mail (queue): {open_count} {noun} open (zie /notifications/niet-verzonden/)",
        "",
    ]


def _sentry_section(tenant: Tenant) -> str:
    """Tekstblok met de recente Sentry-fouten van deze tenant, of "" (fail-open).

    Mag het support-snapshot NOOIT breken: elke fout of lege uitkomst geeft "",
    zodat de support-mail altijd compleet verstuurt - ook als Sentry traag of stuk
    is. Server-side gefilterd op de ``tenant``-tag, dus geen lek tussen tenants.
    """
    try:
        from core.services.monitoring.sentry import get_tenant_sentry_issues

        issues = get_tenant_sentry_issues(tenant.slug, hours=_SNAPSHOT_WINDOW_HOURS, limit=5)
    except Exception:
        return ""
    if not issues:
        return ""

    lines = [f"Sentry-fouten (laatste {_SNAPSHOT_WINDOW_HOURS}u, max 5, deze tenant):"]
    for issue in issues:
        title = str(issue.get("title", ""))[:120]
        count = issue.get("count", 0)
        last_seen = str(issue.get("last_seen", ""))[:16].replace("T", " ")
        lines.append(f"  - {title} ({count}x, laatst {last_seen})")
    return "\n".join(lines)


def build_support_snapshot(tenant: Tenant, user: User, page_path: str) -> str:
    """Plak-klare platte tekst met context + recente tenant-activiteit.

    Bronnen: ActivityLog (backoffice-acties) en AuditLog (order-mutaties),
    laatste 48 uur, samen maximaal 20 regels, nieuwste eerst.
    """
    from datetime import timedelta

    from django.utils import timezone

    from core.models import ActivityLog, AuditLog, TenantStaff

    now = timezone.localtime()
    staff = TenantStaff.objects.filter(user=user, tenant=tenant).first()
    role = staff.get_role_display() if staff else "onbekend"

    lines = [
        f"Datum/tijd : {now:%Y-%m-%d %H:%M} (lokale tijd)",
        f"Bakkerij   : {tenant.name} (slug={tenant.slug}, tenant_id={tenant.pk})",
        f"Backoffice : {tenant.get_backoffice_url()}",
        f"Door       : {user.get_full_name() or user.username}"
        f" <{user.email or 'geen e-mail'}> (username={user.username}, rol={role})",
        f"Pagina     : {page_path or 'onbekend'}",
        f"Versie     : {_read_version()}",
        "",
    ]
    lines.extend(_reconciliatie_lines(tenant))
    lines.extend(_dead_letter_lines(tenant))
    lines.append(
        f"Recente activiteit (laatste {_SNAPSHOT_WINDOW_HOURS}u,"
        f" max {_SNAPSHOT_MAX_ENTRIES}, nieuwste eerst):"
    )

    cutoff = now - timedelta(hours=_SNAPSHOT_WINDOW_HOURS)
    entries: list[tuple[object, str]] = []

    for activity in ActivityLog.objects.filter(tenant=tenant, created_at__gte=cutoff).order_by(
        "-created_at"
    )[:_SNAPSHOT_MAX_ENTRIES]:
        actor = activity.actor.username if activity.actor else "systeem"
        target = f"{activity.target_type}#{activity.target_id or '?'}"
        label = f" ({activity.target_label})" if activity.target_label else ""
        changes = _compact_changes(activity.changes)
        entries.append(
            (
                activity.created_at,
                f"{timezone.localtime(activity.created_at):%d-%m %H:%M}"
                f" [backoffice] {actor}: {activity.action} {target}{label}"
                f"{' ' + changes if changes else ''}",
            )
        )

    for audit in AuditLog.objects.filter(tenant=tenant, timestamp__gte=cutoff).order_by(
        "-timestamp"
    )[:_SNAPSHOT_MAX_ENTRIES]:
        actor = audit.actor_user.username if audit.actor_user else audit.actor_type
        target = f"{audit.target_content_type.model}#{audit.target_id}"
        changes = _compact_changes(audit.field_changes)
        entries.append(
            (
                audit.timestamp,
                f"{timezone.localtime(audit.timestamp):%d-%m %H:%M}"
                f" [order-log] {actor}: {audit.action} {target}"
                f"{' ' + changes if changes else ''}",
            )
        )

    entries.sort(key=lambda item: str(item[0]), reverse=True)
    if entries:
        lines.extend(text for _, text in entries[:_SNAPSHOT_MAX_ENTRIES])
    else:
        lines.append("(geen activiteit in dit venster)")

    sentry_block = _sentry_section(tenant)
    if sentry_block:
        lines.extend(["", sentry_block])

    return "\n".join(lines)


def send_support_question(
    tenant: Tenant,
    user: User,
    message: str,
    page_path: str = "",
) -> bool:
    """Verstuur een supportvraag; True zodra de interne mail weg is.

    Fail-closed vangnet: een leeg bericht wordt geweigerd, ook als een
    caller de buitendeur (SupportQuestionForm) overslaat. De
    bevestigingskopie is best-effort: geen e-mailadres of een kopie-fout
    maakt de al verzonden vraag niet ongeldig.
    """
    from notifications.services import send_email

    message = message.strip()
    if not message:
        return False

    support_email = platform_contact().support_email
    if not support_email:
        logger.error("support_vraag_geen_ontvanger", detail="PLATFORM_SUPPORT_EMAIL is leeg")
        return False

    user_label = user.get_full_name().strip() or user.email.strip() or user.username

    context = {
        "tenant_name": tenant.name,
        "tenant_slug": tenant.slug,
        "user_label": user_label,
        "user_email": user.email,
        "page_path": page_path,
        "message": message,
        "snapshot": build_support_snapshot(tenant, user, page_path),
    }

    internal_sent = send_email(
        template_name="emails/support_question_internal.html",
        context={**context, "subject": f"Supportvraag van {tenant.name} ({user_label})"},
        recipient_email=support_email,
        reply_to=user.email or None,
        tenant=None,
        email_type="support_question",
    )
    if not internal_sent:
        return False

    if user.email:
        send_email(
            template_name="emails/support_question_confirmation.html",
            context={**context, "subject": "We hebben je vraag ontvangen"},
            recipient_email=user.email,
            from_email=formataddr(("MadeFlow Support", support_email)),
            reply_to=support_email,
            tenant=None,
            email_type="support_question_confirmation",
        )

    return True
