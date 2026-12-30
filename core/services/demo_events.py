"""Meter-events van de demo-brug vastleggen (groep B).

Eén dunne, fail-closed schrijf-service: een geldig event aan een bestaande invite
hangen, idempotent per type. Geen demo-context (invite ``None``) of een onbekend
type = no-op, nooit een crash - de meter mag een echte flow (shop-tour, demo-login)
nooit breken.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.models import DemoInvite, DemoInviteEvent

if TYPE_CHECKING:
    from core.models import Tenant

_VALID_TYPES = frozenset(DemoInviteEvent.Type.values)


def resolve_invite(
    *,
    tenant: Tenant | None,
    invite_id: object,
) -> DemoInvite | None:
    """Haal de invite tenant-scoped op uit een (mogelijk gemanipuleerd) id.

    De cross-tenant-grendel voor de fire-punten (COMMIT_07b): een token-iid dat naar
    de invite van een ándere tenant wijst, levert ``None`` (en dus geen event).

    Fail-closed:
    - ``tenant`` is ``None`` of ``invite_id`` is geen ``int`` -> ``None``.
    - geen invite met dat id binnen ``tenant`` -> ``None``.
    """
    if tenant is None or not isinstance(invite_id, int):
        return None
    invite: DemoInvite | None = DemoInvite.objects.for_tenant(tenant).filter(pk=invite_id).first()
    return invite


def record_demo_event(
    *,
    invite: DemoInvite | None,
    event_type: str,
) -> DemoInviteEvent | None:
    """Leg een meter-event vast aan ``invite``; geef het record terug of ``None``.

    Waarheids-contract:
    - ``invite is None`` -> ``None`` (geen demo-context, fail-closed no-op).
    - ``event_type`` niet in {opened, customer_journey, backoffice} -> ``None``.
    - ``(invite, type)`` bestaat al -> het bestaande record (idempotent, geen
      tweede rij dankzij de unique-constraint).
    - Anders -> een nieuw record.
    """
    if invite is None:
        return None
    if event_type not in _VALID_TYPES:
        return None
    event, _ = DemoInviteEvent.objects.get_or_create(invite=invite, type=event_type)
    return event
