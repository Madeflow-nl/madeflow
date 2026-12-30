"""Audit-helpers voor het orders-domein die naar de generieke `AuditLog` schrijven.

Wordt aangeroepen vanuit `OrderEditService` en backoffice edit-paden. Per
mutatie één helper. Alle helpers nemen `actor_user` (default `None`) en
`actor_type` (default `ActorType.SYSTEM`) zodat bestaande callers geen update
nodig hebben - shop/backoffice-views kunnen actor-info expliciet doorgeven
als die beschikbaar is.

Geen IP/user-agent (privacy-besluit, zie PLAN_ORDER_WIJZIGING beslissing 10).
"""

from __future__ import annotations

from datetime import date, time
from typing import TYPE_CHECKING, Any

from django.contrib.contenttypes.models import ContentType

from core.models.audit_log import ActorType, AuditLog

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from orders.models import Order, OrderLine, PickupLocation


def _audit(
    *,
    order: Order,
    action: str,
    field_changes: dict[str, Any],
    actor_user: User | None,
    actor_type: str,
) -> AuditLog:
    """Schrijf één AuditLog-entry voor een Order-target. Helper-internal."""
    ct = ContentType.objects.get_for_model(order.__class__)
    return AuditLog.objects.create(
        tenant_id=order.tenant_id,
        target_content_type=ct,
        target_id=order.pk,
        actor_user=actor_user,
        actor_type=actor_type,
        action=action,
        field_changes=field_changes,
    )


def log_order_line_added(
    order: Order,
    line: OrderLine,
    actor_user: User | None = None,
    actor_type: str = ActorType.SYSTEM,
) -> AuditLog:
    return _audit(
        order=order,
        action="line_added",
        field_changes={
            "line_id": line.id,
            "product_id": line.product_id,
            "quantity": line.quantity,
            "unit_price": str(line.unit_price),
        },
        actor_user=actor_user,
        actor_type=actor_type,
    )


def log_kassa_retour(
    order: Order,
    *,
    bedrag: Any,
    reden: str,
    refund_methode: str,
    actor_user: User | None = None,
    actor_type: str = ActorType.SYSTEM,
) -> AuditLog:
    """Audit-regel voor een kassa-retour (COMMIT_4): wie/wanneer/order/bedrag/reden/methode."""
    return _audit(
        order=order,
        action="kassa_retour",
        field_changes={
            "bedrag": str(bedrag),
            "reden": reden,
            "refund_methode": refund_methode,
        },
        actor_user=actor_user,
        actor_type=actor_type,
    )


def log_kassa_cash_refund(
    order: Order,
    *,
    bedrag: Any,
    idempotency_key: str,
    actor_user: User | None = None,
    actor_type: str = ActorType.SYSTEM,
) -> AuditLog:
    """Audit-regel voor een contant-terug aan de balie (COMMIT_4): order verlaagd,
    verschil contant terugbetaald. ``idempotency_key`` borgt geen dubbele boeking."""
    return _audit(
        order=order,
        action="kassa_cash_refund",
        field_changes={"bedrag": str(bedrag), "idempotency_key": idempotency_key},
        actor_user=actor_user,
        actor_type=actor_type,
    )


def log_verschil_terugstorten(
    order: Order,
    *,
    bedrag: Any,
    refunds: list[dict[str, Any]],
    mislukt: Any,
    actor_user: User | None = None,
    actor_type: str = ActorType.STAFF,
) -> AuditLog:
    """Audit-regel voor een Mollie-terugstorting van het te veel betaalde verschil
    na het verlagen van een betaalde bestelling (backoffice). ``refunds`` noemt per
    betaling het deelbedrag; ``mislukt`` is het deel dat niet gestart kon worden."""
    return _audit(
        order=order,
        action="verschil_terugstorten",
        field_changes={"bedrag": str(bedrag), "refunds": refunds, "mislukt": str(mislukt)},
        actor_user=actor_user,
        actor_type=actor_type,
    )


def log_kassa_upsell(
    order: Order,
    *,
    idempotency_key: str,
    lines: list[dict[str, Any]],
    new_total: Any,
    actor_user: User | None = None,
    actor_type: str = ActorType.STAFF,
) -> AuditLog:
    """Audit-regel voor kassa-upsell (extra artikelen op een afhaal-order).

    De entry is tegelijk het duurzame idempotentie-anker:
    ``kassa.services.upsell`` checkt onder de order-lock of er al een entry
    met deze ``idempotency_key`` bestaat (zelfde transactie als de
    regel-toevoegingen, dus atomair; een retry voegt nooit dubbel toe).
    """
    return _audit(
        order=order,
        action="kassa_upsell",
        field_changes={
            "idempotency_key": idempotency_key,
            "lines": lines,
            "new_total": str(new_total),
        },
        actor_user=actor_user,
        actor_type=actor_type,
    )


def log_kassa_sale(
    order: Order,
    *,
    total: Any,
    payment_method: str,
    actor_user: User | None = None,
    actor_type: str = ActorType.STAFF,
    extra_bij: str = "",
) -> AuditLog:
    """Audit-regel voor een toonbankverkoop aan de kassa (observability COMMIT_8b).

    De meest voorkomende kassa-actie verscheen niet in het support-snapshot
    (retour en upsell wel). Voedt nu `build_support_snapshot` via AuditLog.
    `extra_bij` = ordernummer van de afhaalorder bij een losse bon.
    """
    field_changes = {"total": str(total), "payment_method": payment_method}
    if extra_bij:
        field_changes["extra_bij"] = extra_bij
    return _audit(
        order=order,
        action="kassa_sale",
        field_changes=field_changes,
        actor_user=actor_user,
        actor_type=actor_type,
    )


def log_kassa_pickup_settle(
    order: Order,
    *,
    kassa_action: str,
    method: str,
    total: Any,
    actor_user: User | None = None,
    actor_type: str = ActorType.STAFF,
) -> AuditLog:
    """Audit-regel voor het afrekenen/afhalen van een afhaal-order aan de kassa.

    ``kassa_action`` = ``mark_picked_up`` (alleen markeren) of ``settle_and_pickup``
    (saldo innen + markeren). Observability COMMIT_8b.
    """
    return _audit(
        order=order,
        action="kassa_pickup_settle",
        field_changes={"kassa_action": kassa_action, "method": method, "total": str(total)},
        actor_user=actor_user,
        actor_type=actor_type,
    )


def log_order_line_removed(
    order: Order,
    removed_line_data: dict[str, Any],
    actor_user: User | None = None,
    actor_type: str = ActorType.SYSTEM,
) -> AuditLog:
    """`removed_line_data` is een dict van wat de regel WAS (gevuld door caller voor delete)."""
    return _audit(
        order=order,
        action="line_removed",
        field_changes=removed_line_data,
        actor_user=actor_user,
        actor_type=actor_type,
    )


def log_order_line_quantity_changed(
    order: Order,
    line: OrderLine,
    old_qty: int,
    new_qty: int,
    actor_user: User | None = None,
    actor_type: str = ActorType.SYSTEM,
) -> AuditLog:
    return _audit(
        order=order,
        action="line_quantity_changed",
        field_changes={
            "line_id": line.id,
            "quantity": {"old": old_qty, "new": new_qty},
        },
        actor_user=actor_user,
        actor_type=actor_type,
    )


def log_pickup_date_changed(
    order: Order,
    old_date: date | None,
    new_date: date | None,
    forced: bool = False,
    actor_user: User | None = None,
    actor_type: str = ActorType.SYSTEM,
) -> AuditLog:
    # Bezorg-orders loggen onder hun echte veld (delivery_date); de actie-naam
    # blijft pickup_date_changed zodat bestaande log-filters/weergave werken.
    date_field = "delivery_date" if order.fulfilment_type == "delivery" else "pickup_date"
    field_changes: dict[str, object] = {
        date_field: {
            "old": old_date.isoformat() if old_date else None,
            "new": new_date.isoformat() if new_date else None,
        },
    }
    if forced:
        # De bakker zette door ondanks de capaciteitsmelding.
        field_changes["forced"] = True
    return _audit(
        order=order,
        action="pickup_date_changed",
        field_changes=field_changes,
        actor_user=actor_user,
        actor_type=actor_type,
    )


def log_pickup_slot_changed(
    order: Order,
    old_slot: time | None,
    new_slot: time | None,
    forced: bool = False,
    actor_user: User | None = None,
    actor_type: str = ActorType.SYSTEM,
) -> AuditLog:
    """Audit het wijzigen van het afhaal-tijdsblok.

    ``forced=True`` markeert dat de bakker een vol blok bewust heeft overschreven
    (force-override). De acceptance-criteria vereisen een herkenbare audit-entry
    bij zo'n override.
    """
    return _audit(
        order=order,
        action="pickup_slot_changed",
        field_changes={
            "pickup_time_start": {
                "old": f"{old_slot:%H:%M}" if old_slot else None,
                "new": f"{new_slot:%H:%M}" if new_slot else None,
            },
            "forced": forced,
        },
        actor_user=actor_user,
        actor_type=actor_type,
    )


def log_pickup_location_changed(
    order: Order,
    old_loc: PickupLocation | None,
    new_loc: PickupLocation | None,
    actor_user: User | None = None,
    actor_type: str = ActorType.SYSTEM,
) -> AuditLog:
    return _audit(
        order=order,
        action="pickup_location_changed",
        field_changes={
            "pickup_location": {
                "old_id": old_loc.id if old_loc else None,
                "old_name": old_loc.name if old_loc else None,
                "new_id": new_loc.id if new_loc else None,
                "new_name": new_loc.name if new_loc else None,
            },
        },
        actor_user=actor_user,
        actor_type=actor_type,
    )


def log_order_edited_after_completion(
    order: Order,
    actor_user: User | None = None,
    actor_type: str = ActorType.SYSTEM,
) -> AuditLog:
    """Marker-entry voor line-edits op orders die al completed waren.

    Geschreven door `OrderEditService.update_order_lines` en `.add_order_line`
    wanneer `order.status == "completed"` bij entry. Naast de bestaande
    line-level audit-events (line_added/line_quantity_changed/line_removed),
    zodat BTW-controle en administratie kunnen onderscheiden of een edit
    NA uitlevering plaatsvond.

    Geen line-detail in payload - dat zit in de bestaande line-events binnen
    dezelfde transactie.

    Achtergrond: order 2026-0119 + can_edit_lines-versoepeling (zie
    `docs/features/completed-onaccount-edit.md`).
    """
    return _audit(
        order=order,
        action="edit_after_completion",
        field_changes={
            "order_status_at_edit": order.status,
            "invoice_id_at_edit": order.invoice_id,
            "payment_method": order.payment_method,
        },
        actor_user=actor_user,
        actor_type=actor_type,
    )


def log_pakketten(
    order: Order,
    oud: int,
    nieuw: int,
    *,
    herrekend: bool,
    actor_user: User | None = None,
    actor_type: str = ActorType.SYSTEM,
) -> AuditLog:
    """Aantal pakketten van een post-order na een wijziging (docs/features/verzenden-per-post.md).

    ``herrekend`` = de verzendregel is aangepast (order nog onbetaald). Anders was de
    order al (deels) betaald: de regel bleef staan en dit is de waarschuwing voor de
    bakker in de logboek-tab. Aantal 0 = gratis verzending (geen verzendregel).
    """
    return _audit(
        order=order,
        action="pakketten_herrekend" if herrekend else "pakketten_niet_herrekend",
        field_changes={"pakketten": {"old": oud, "new": nieuw}},
        actor_user=actor_user,
        actor_type=actor_type,
    )


def log_agent_wijziging(
    order: Order,
    *,
    actor_user: User | None,
    sleutel: str,
    overrulen: bool = False,
    reden: str = "",
) -> AuditLog:
    """Marker-entry: deze wijziging kwam via de agent-ingang (ADR-0018).

    Naast de gewone regel-events in dezelfde transactie; de Logs-tab toont "via agent
    <sleutel>" en bij een overschreden capaciteit de reden.
    """
    return _audit(
        order=order,
        action="agent_wijziging",
        field_changes={"sleutel": sleutel, "overrulen": overrulen, "reden": reden},
        actor_user=actor_user,
        actor_type=ActorType.API,
    )
