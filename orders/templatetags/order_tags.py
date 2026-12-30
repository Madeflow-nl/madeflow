"""Template filters for order status display."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from django import template
from django.utils.safestring import mark_safe
from django.utils.translation import gettext, pgettext

from core.constants import (
    EMAIL_EVENT_BADGE_CLASSES,
    EMAIL_EVENT_LABELS,
    INVOICE_STATUS_BADGE_CLASSES,
    INVOICE_STATUS_LABELS,
    STATUS_BADGE_CLASSES,
    STATUS_DOT_COLORS,
    STATUS_LABELS,
)

register = template.Library()


@register.filter
def dashboard_badge(tekst: str) -> str:
    """De weergave van een dashboard-badge; de Nederlandse tekst blijft de sleutel voor de logica."""
    labels = {
        "Inplannen": gettext("Inplannen"),
        "Betaling open": gettext("Betaling open"),
        "Factuur open": gettext("Factuur open"),
    }
    return labels.get(tekst, tekst)


@register.filter
def status_label(status: str) -> str:
    """Het label van een order-status in de taal van het verzoek (Nederlands is de bron)."""
    from orders.services.status_track import status_naam

    return status_naam(status)


@register.filter
def status_badge_class(status: str) -> str:
    """Return badge CSS class voor een order-status."""
    return STATUS_BADGE_CLASSES.get(status, "badge--neutral")


@register.filter
def status_dot_color(status: str) -> str:
    """Return CSS color value voor status-dot."""
    return STATUS_DOT_COLORS.get(status, "var(--color-text-light)")


def _status_action_labels() -> dict[str, str]:
    return {
        "processing": gettext("In behandeling nemen"),
        "ready_pickup": gettext("Klaarzetten voor afhaal"),
        "ready_shipping": gettext("Klaarzetten voor verzending"),
        "completed": pgettext("statusactie", "Bestelling afronden"),
    }


@register.filter
def status_action_label(status: str) -> str:
    """Actie-formulering voor een doorzet-chip (bv. 'completed' -> 'Bestelling afronden').

    De doorzet-chip in de status-track is een actie die de medewerker uitvoert,
    dus toont een werkwoord i.p.v. de toestand-naam. Fallback naar het gewone
    statuslabel voor statussen zonder actie-tekst.
    """
    return _status_action_labels().get(status) or status_label(status)


def _status_hints() -> dict[str, str]:
    return {
        "pending": gettext("wacht op betaling"),
        "processing": gettext("in productie"),
        "ready_pickup": gettext("klant kan komen ophalen"),
        "ready_shipping": gettext("track en trace optioneel"),
        "completed": gettext("order is voltooid"),
        "cancelled": gettext("geannuleerd, geen verdere actie"),
        "refunded": gettext("klant heeft refund ontvangen"),
        "failed": gettext("betaling mislukt, herstart mogelijk"),
    }


@register.simple_tag
def status_hint(status: str) -> str:
    """Korte beschrijving onder een status-label in keuze-modals."""
    return _status_hints().get(status, "")


@register.filter
def invoice_status_label(status: str) -> str:
    """Vertaal interne invoice-status naar Nederlands label.

    Status-keys uit Invoice.status property: paid|sent|overdue|final|draft, en voor
    een creditfactuur refund_open|refund_running|refund_failed|refunded.
    """
    return str(INVOICE_STATUS_LABELS.get(status, status))


@register.filter
def invoice_status_badge_class(status: str) -> str:
    """Return badge CSS class voor een invoice-status."""
    return INVOICE_STATUS_BADGE_CLASSES.get(status, "badge--neutral")


@register.filter
def email_event_label(event_type: str) -> str:
    """Label van een Mailgun delivery-event-type in de taal van het verzoek.

    ``EMAIL_EVENT_LABELS`` in ``core/constants.py`` blijft de Nederlandse bron.
    """
    vertaald = {
        "delivered": pgettext("mailstatus", "Bezorgd"),
        "permanent_fail": gettext("Bounced"),
        "temporary_fail": gettext("Tijdelijk mislukt"),
        "complained": gettext("Klacht (spam)"),
    }
    return vertaald.get(event_type) or EMAIL_EVENT_LABELS.get(event_type, event_type)


@register.filter
def email_event_badge_class(event_type: str) -> str:
    """Return badge CSS class voor een Mailgun delivery-event-type."""
    return EMAIL_EVENT_BADGE_CLASSES.get(event_type, "badge--neutral")


def _fmt_iso_date(iso: str | None) -> str:
    """Toon een ISO-datum als dd-mm-jjjj; val terug op de ruwe waarde."""
    if not iso:
        return gettext("geen")
    try:
        return datetime.strptime(iso, "%Y-%m-%d").strftime("%d-%m-%Y")
    except (ValueError, TypeError):
        return str(iso)


@register.filter
def audit_description(entry: Any) -> str:
    """Mens-leesbare omschrijving van een AuditLog-entry voor de Logs-tab.

    Leest `action` + `field_changes`. Onbekende acties vallen terug op de ruwe
    actie-naam zodat een nieuw event-type nooit een crash geeft, alleen minder
    leesbare tekst tot hier een tak voor bijkomt.
    """
    action = getattr(entry, "action", "") or ""
    fc = getattr(entry, "field_changes", None) or {}
    geen = gettext("geen")

    if action == "pickup_date_changed":
        # Bezorg-orders loggen onder delivery_date (zelfde actie-naam).
        if "delivery_date" in fc:
            d = fc.get("delivery_date", {})
            return gettext("Bezorgdatum: %(oud)s → %(nieuw)s") % {
                "oud": _fmt_iso_date(d.get("old")),
                "nieuw": _fmt_iso_date(d.get("new")),
            }
        d = fc.get("pickup_date", {})
        return gettext("Afhaaldatum: %(oud)s → %(nieuw)s") % {
            "oud": _fmt_iso_date(d.get("old")),
            "nieuw": _fmt_iso_date(d.get("new")),
        }
    if action == "pickup_slot_changed":
        s = fc.get("pickup_time_start", {})
        waarden = {"oud": s.get("old") or geen, "nieuw": s.get("new") or geen}
        if fc.get("forced"):
            return gettext("Tijdsblok: %(oud)s → %(nieuw)s (vol blok overschreven)") % waarden
        return gettext("Tijdsblok: %(oud)s → %(nieuw)s") % waarden
    if action == "pickup_location_changed":
        loc = fc.get("pickup_location", {})
        return gettext("Afhaallocatie: %(oud)s → %(nieuw)s") % {
            "oud": loc.get("old_name") or geen,
            "nieuw": loc.get("new_name") or geen,
        }
    if action == "line_added":
        return gettext("Regel toegevoegd (aantal %(aantal)s)") % {"aantal": fc.get("quantity", "?")}
    if action == "line_removed":
        return gettext("Regel verwijderd")
    if action == "line_quantity_changed":
        q = fc.get("quantity", {})
        return gettext("Aantal gewijzigd: %(oud)s → %(nieuw)s") % {
            "oud": q.get("old", "?"),
            "nieuw": q.get("new", "?"),
        }
    if action == "edit_after_completion":
        return gettext("Bewerkt na afronding")
    if action == "agent_wijziging":
        txt = f"Via agent {fc.get('sleutel', '?')}"
        if fc.get("overrulen"):
            txt += f" (capaciteit overschreden: {fc.get('reden', '')})"
        return txt
    if action in ("pakketten_herrekend", "pakketten_niet_herrekend"):
        p = fc.get("pakketten", {})
        waarden = {"oud": p.get("old", "?"), "nieuw": p.get("new", "?")}
        if action == "pakketten_herrekend":
            return (
                gettext("Verzending herrekend: %(oud)s → %(nieuw)s pakketten (0 = gratis)")
                % waarden
            )
        return (
            gettext(
                "Let op: het gewicht vraagt nu %(nieuw)s pakketten (0 = gratis), de verzendregel "
                "staat op %(oud)s. Niet aangepast omdat er al betaald is."
            )
            % waarden
        )
    return action


@register.simple_tag
def status_maps_json() -> str:
    """Output STATUS_LABELS, STATUS_BADGE_CLASSES en STATUS_DOT_COLORS als JS globals."""
    return mark_safe(  # noqa: S308 — hardcoded dicts, no user input
        "<script>"
        f"window.__statusLabels={json.dumps(STATUS_LABELS)};"
        f"window.__statusBadgeClasses={json.dumps(STATUS_BADGE_CLASSES)};"
        f"window.__statusDotColors={json.dumps(STATUS_DOT_COLORS)};"
        "</script>"
    )
