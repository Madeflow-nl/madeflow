"""Status-track builder voor de order-detail sidebar.

Levert per order een lijst van vier stages (Wacht op betaling, In behandeling,
Klaar voor afhaal/verzending, Voltooid) met state-info, timestamp en de
form-action-url voor transitie. De template `_status_track.html` rendert
hieruit een verticale tijdlijn waarop de bakker kan klikken om een
transitie te doen.

Snapshot vs live state
----------------------
Twee bronnen worden gemerged:
  - **Live state**: `order.status` (huidige waarde in DB).
  - **Snapshot timestamps**: `order.status_logs.all()` (OrderStatusLog rows,
    pre-gefetched via view-laag `prefetch_related("status_logs")` zodat hier
    geen extra query loopt).

De huidige stap-state komt altijd uit `order.status`. Historische timestamps
komen uit de log. Bij rollback of replay blijven de timestamps consistent met
de log; live state blijft altijd actueel.

Terminal-states (cancelled / refunded / failed) liggen niet op de happy-path.
Dan toont de track alleen de stages die de order volgens de log echt bereikt
heeft, gevolgd door een eigen rode stap (`is_terminal_red=True`) met het
tijdstip en de reden uit de log. Zo kleurt een nooit betaalde, automatisch
geannuleerde order niet ten onrechte "In behandeling" groen (order 2026-2351).
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Literal, TypedDict

from django.utils.translation import pgettext

from core.constants import (
    ORDER_STATUS_CANCELLED,
    ORDER_STATUS_COMPLETED,
    ORDER_STATUS_FAILED,
    ORDER_STATUS_PENDING,
    ORDER_STATUS_PROCESSING,
    ORDER_STATUS_READY_PICKUP,
    ORDER_STATUS_READY_SHIPPING,
    ORDER_STATUS_REFUNDED,
    STATUS_LABELS,
)
from orders.services.order_status import TRANSITIONS

if TYPE_CHECKING:
    from orders.models import Order, OrderStatusLog


StepState = Literal["done", "current", "upcoming", "disabled"]


class StatusTrackStep(TypedDict):
    """Eén stage in de verticale status-track."""

    value: str
    label: str
    state: StepState
    timestamp: datetime | None
    transition_action_url: str | None
    is_terminal_red: bool
    reason: str


_TERMINAL_RED_STATES: frozenset[str] = frozenset(
    {ORDER_STATUS_CANCELLED, ORDER_STATUS_REFUNDED, ORDER_STATUS_FAILED}
)


def build_status_track(
    order: Order,
    update_status_url: str,
) -> list[StatusTrackStep]:
    """Bouwt de status-track voor de order-detail sidebar.

    Args:
        order: De order. `order.status_logs.all()` wordt gelezen; view moet
            `prefetch_related("status_logs")` doen om N+1 te voorkomen.
        update_status_url: De reverse-d URL naar `orders:update_status` voor
            deze order. Wordt op klikbare stappen gezet als form-action.

    Returns:
        Happy-path: de stages in volgorde (4, of 3 bij digitaal). Terminal-state:
        alleen de bereikte stages plus één rode slotstap.
    """
    logs = list(order.status_logs.all())
    stages = _stages_for(order)
    if order.status in _TERMINAL_RED_STATES:
        return _build_off_path_track(order, stages, logs)
    allowed_next = set(TRANSITIONS.get(order.status, []))

    # Post: "onderweg" zet alleen de vervoerder (eerste scan), nooit een klik hier.
    is_post = bool(order.shipping_method)
    track: list[StatusTrackStep] = []
    for stage in stages:
        state = _compute_state(stage, order.status, stages, allowed_next)
        if is_post and stage == ORDER_STATUS_READY_SHIPPING and state == "upcoming":
            state = "disabled"
        track.append(
            StatusTrackStep(
                value=stage,
                label=_stage_label(stage, is_post, order.is_intern),
                state=state,
                timestamp=_find_timestamp(stage, logs),
                transition_action_url=update_status_url if state == "upcoming" else None,
                is_terminal_red=False,
                reason="",
            )
        )
    return track


def _stages_for(order: Order) -> tuple[str, ...]:
    """Happy-path-volgorde; de ready-stap volgt order.fulfilment_type."""
    if order.is_intern:
        # Eigen verkooppunt: geen betaling, dus geen stap "Wacht op betaling".
        return (ORDER_STATUS_PROCESSING, ORDER_STATUS_READY_PICKUP, ORDER_STATUS_COMPLETED)
    if order.is_digital:
        # Recepten per mail: geen klaarzetten, dus geen stap "Klaar voor afhaal".
        return (ORDER_STATUS_PENDING, ORDER_STATUS_PROCESSING, ORDER_STATUS_COMPLETED)
    ready_status = (
        ORDER_STATUS_READY_SHIPPING
        if order.fulfilment_type == "delivery"
        else ORDER_STATUS_READY_PICKUP
    )
    return (ORDER_STATUS_PENDING, ORDER_STATUS_PROCESSING, ready_status, ORDER_STATUS_COMPLETED)


def status_naam(status: str) -> str:
    """Het label van een order-status in de taal van het verzoek (Nederlands is de bron)."""
    from orders.models import Order

    label = dict(Order.STATUS_CHOICES).get(status)
    return str(label) if label is not None else STATUS_LABELS.get(status, status)


def _stage_label(stage: str, is_post: bool, is_intern: bool = False) -> str:
    if is_intern and stage == ORDER_STATUS_READY_PICKUP:
        return pgettext("interne bestelling", "Klaar voor vertrek")
    if is_post and stage == ORDER_STATUS_READY_SHIPPING:
        return pgettext("verzendstap", "Onderweg")
    return status_naam(stage)


def _build_off_path_track(
    order: Order,
    stages: tuple[str, ...],
    logs: list[OrderStatusLog],
) -> list[StatusTrackStep]:
    """Track voor cancelled/refunded/failed: bereikte stages, dan de rode slotstap.

    Niet-klikbaar: vanuit een terminal-state loopt een eventuele transitie
    (failed -> pending) via "Andere status".
    """
    reached = _reached_stages(order.status, stages, logs)
    is_post = bool(order.shipping_method)
    track: list[StatusTrackStep] = [
        StatusTrackStep(
            value=stage,
            label=_stage_label(stage, is_post, order.is_intern),
            state="done",
            timestamp=_find_timestamp(stage, logs),
            transition_action_url=None,
            is_terminal_red=False,
            reason="",
        )
        for stage in stages
        if stage in reached
    ]
    terminal_log = next((log for log in logs if log.new_status == order.status), None)
    track.append(
        StatusTrackStep(
            value=order.status,
            label=status_naam(order.status),
            state="current",
            timestamp=terminal_log.created_at if terminal_log else None,
            transition_action_url=None,
            is_terminal_red=True,
            reason=terminal_log.reason if terminal_log else "",
        )
    )
    return track


def _reached_stages(
    current: str,
    stages: tuple[str, ...],
    logs: list[OrderStatusLog],
) -> set[str]:
    """Stages die de order volgens de status-log ooit gehad heeft.

    Elke order start in pending, ook als de log die stap mist. Zonder enige
    log (orders van vóór de log) vallen we terug op wat de terminal-state
    zeker impliceert: refunded komt pas na betaling, dus de hele happy-path;
    cancelled en failed alleen pending, want verder raden is precies de
    fout die order 2026-2351 groen "In behandeling" gaf.
    """
    if not logs:
        if current == ORDER_STATUS_REFUNDED:
            return set(stages)
        return {ORDER_STATUS_PENDING}
    seen = {log.new_status for log in logs} | {log.old_status for log in logs}
    return {stage for stage in stages if stage in seen} | {ORDER_STATUS_PENDING}


def _compute_state(
    stage: str,
    current: str,
    stages: tuple[str, ...],
    allowed_next: set[str],
) -> StepState:
    """Bepaal de state van een stage in de track (alleen happy-path).

    Sequentiële logica (visual stepper):
      - stage == current EN current is de laatste happy-path stage (completed)
        -> "done" (track is volbracht, visueel groen ipv accent).
      - stage == current -> "current".
      - stage voor current in happy-path -> "done".
      - stage is direct na current EN is een valid transitie -> "upcoming".
      - alle andere stages na current -> "disabled".

    De bakker kan dus alleen de natuurlijke volgende stap doen vanaf de
    track. Skipping (bv. processing -> completed) is bewust niet klikbaar:
    daarvoor is de "Andere status ▾"-link onderaan de track. Dat voorkomt
    fouten ("ik dacht dat ik op afhaal klikte maar het was completed").
    """
    if stage == current:
        if stages.index(stage) == len(stages) - 1:
            return "done"
        return "current"
    if current not in stages:
        # Bv. ready_shipping bij een afhaalorder: geen anker in deze track.
        return "disabled"
    current_idx = stages.index(current)
    stage_idx = stages.index(stage)
    if stage_idx < current_idx:
        return "done"
    if stage_idx == current_idx + 1 and stage in allowed_next:
        return "upcoming"
    return "disabled"


def _find_timestamp(stage: str, logs: list[OrderStatusLog]) -> datetime | None:
    """Geef de timestamp van de meest recente transitie NAAR deze stage."""
    for log in logs:
        if log.new_status == stage:
            return log.created_at
    return None
