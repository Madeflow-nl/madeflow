"""Kassa-upsell: extra artikelen toevoegen aan een bestaande afhaal-order.

Hergebruikt de bestaande bouwstenen (geen drift):
- ``OrderEditService.add_order_line``: prijs per klant-categorie, opties,
  capaciteit, dedupe-merge, audit per regel en totalen-herberekening.
- ``handle_order_lines_added_for_daily_revenue`` (dagomzet-reparatie): als de
  dagomzet van de besteldag al geboekt/gesynct is, wordt herberekend of een
  correctie geboekt.
- ``log_kassa_upsell``: herkenbare audit-entry EN duurzaam idempotentie-anker.

Alles-of-niets: regel-toevoegingen, audit-entry en dagomzet-reparatie zitten
in EEN transactie onder een rij-lock op de order. Faalt een regel
(capaciteit, onbekend product, optie niet beschikbaar), dan wordt niets
toegevoegd en niets geboekt. Een retry met dezelfde ``idempotency_key`` ziet
de audit-entry en geeft de bestaande staat terug zonder mutatie.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils.translation import gettext

from core.logging import get_logger
from core.models.audit_log import ActorType, AuditLog
from kassa.services.afhaal_edit import _serialize_lines
from orders.models import Order, OrderLine
from orders.services.audit import log_kassa_upsell
from orders.services.daily_revenue_correction import handle_order_lines_added_for_daily_revenue
from orders.services.order_edit import NON_EDITABLE_STATUSES, OrderEditService

if TYPE_CHECKING:
    from uuid import UUID

    from django.contrib.auth.models import User

    from core.models import Tenant

logger = get_logger(__name__)

# Statussen waarop geen upsell mag. Spiegel van order_edit, maar strenger dan
# can_edit_lines: ook het completed/on_account-venster weigert aan de kassa.
UPSELL_BLOCKED_STATUSES = frozenset(NON_EDITABLE_STATUSES)
MAX_UPSELL_LINES = 20

_ZERO = Decimal("0.00")


class UpsellError(Exception):
    """Upsell kan niet uitgevoerd worden op deze order (fail-closed)."""


def _check_upsellable(order: Order, fulfilment_types: tuple[str, ...]) -> None:
    """Fail-closed guards (ADR-0002 regel 2), ook al valideert de serializer.

    ``fulfilment_types`` is de toegestane soort(en) bestelling. De kassa-upsell
    geeft ``("pickup",)`` mee; het tafelplan ``("counter",)``, omdat een tafel
    een lopende toonbank-order is waaraan bijbesteld wordt.
    """
    if order.fulfilment_type not in fulfilment_types:
        raise UpsellError(gettext("Deze bestelling kan geen extra artikelen krijgen."))
    if order.status in UPSELL_BLOCKED_STATUSES:
        raise UpsellError(
            gettext("Order met status '%(status)s' kan geen extra artikelen krijgen.")
            % {"status": order.status}
        )
    if order.invoice_id is not None:
        raise UpsellError(
            gettext("Order is al gefactureerd; extra artikelen via een losse verkoop.")
        )
    if order.is_split_parent:
        raise UpsellError(gettext("Gesplitste bestelling: voeg toe op de deelbestelling."))


def _response(order: Order, *, created: bool) -> dict[str, Any]:
    """Respons-contract voor UI en delta-afrekenen: de UI rekent nooit zelf.

    ``openstaand_saldo`` komt uit ``Order.outstanding_balance`` (totaal minus de
    som van alle betaalde payments), de gedeelde bron met de kassa-settle/QR-flow.
    ``lines`` (zelfde shape als de edit-respons) zodat de kassa-kaart het zojuist
    toegevoegde artikel meteen in het inhoud-lijstje toont en bewerkbaar/
    verwijderbaar maakt (anders blijft de kaart de pre-upsell-regels tonen).
    """
    return {
        "order_id": order.pk,
        "new_total": str(order.total),
        "openstaand_saldo": str(order.outstanding_balance),
        "lines": _serialize_lines(order),
        "created": created,
    }


def _upsell_already_processed(tenant: Tenant, order: Order, idempotency_key: UUID) -> bool:
    """Bestaat er al een kassa_upsell-audit-entry met deze key? (idempotentie)."""
    ct = ContentType.objects.get_for_model(Order)
    return bool(
        AuditLog.objects.for_tenant(tenant)
        .filter(
            target_content_type=ct,
            target_id=order.pk,
            action="kassa_upsell",
            field_changes__idempotency_key=str(idempotency_key),
        )
        .exists()
    )


def _delta_lines(order: Order, before: dict[int, tuple[int, Decimal, Decimal]]) -> list[OrderLine]:
    """Bouw delta-regels voor de dagomzet-reparatie.

    Contract van ``handle_order_lines_added_for_daily_revenue``: nieuwe regel
    -> de opgeslagen regel zelf; gemergde regel -> ONBEWAARDE kopie met alleen
    het verschil (incl. ``unit_price_incl`` voor de btw-stand-detectie).
    """
    deltas: list[OrderLine] = []
    for line in order.lines.all():
        prev = before.get(line.pk)
        if prev is None:
            deltas.append(line)
            continue
        delta_qty = line.quantity - prev[0]
        delta_excl = (line.total_price or _ZERO) - prev[1]
        delta_tax = (line.total_tax or _ZERO) - prev[2]
        if delta_qty == 0 and delta_excl == _ZERO:
            continue
        deltas.append(
            OrderLine(
                order=order,
                product=line.product,
                quantity=delta_qty,
                unit_price=line.unit_price,
                unit_price_incl=line.unit_price_incl,
                total_price=delta_excl,
                total_tax=delta_tax,
                tax_rate=line.tax_rate,
            )
        )
    return deltas


def _upsell_audit_entry(line: dict[str, Any]) -> dict[str, Any]:
    """Audit-payload per upsell-regel: product-vorm of vrije-regel-vorm."""
    if line.get("free_amount") is not None:
        return {
            "free_amount": str(line["free_amount"]),
            "preset_id": line.get("preset_id"),
            "vat_category_id": line.get("vat_category_id"),
            "description": line.get("description", ""),
        }
    return {
        "product_id": int(line["product_id"]),
        "quantity": int(line["quantity"]),
        "selected_option_ids": list(line.get("selected_option_ids", [])),
    }


def _keuzes(line: dict[str, Any]) -> list[tuple[int, int]] | None:
    """Keuzes met aantal van een upsell-regel (ADR-0025); None = oud protocol met id's."""
    keuzes = line.get("keuzes")
    if keuzes is None:
        return None
    return [(int(k["keuze_id"]), int(k.get("aantal", 1))) for k in keuzes]


def add_upsell_lines(
    *,
    tenant: Tenant,
    order_id: int,
    lines: list[dict[str, Any]],
    idempotency_key: UUID,
    actor: User | None = None,
    fulfilment_types: tuple[str, ...] = ("pickup",),
) -> dict[str, Any]:
    """Voeg extra artikelen toe aan een afhaal-order (kassa-upsell).

    Raises:
        UpsellError: onbekende order, geblokkeerde status, factuur, split,
            lege of te lange regel-lijst (-> 409 in de view).
        ValueError: capaciteit, onbekend product of optie niet beschikbaar,
            uit ``add_order_line`` (-> 400 in de view; transactie rolt terug).
    """
    if not lines:
        raise UpsellError(gettext("Geen regels om toe te voegen."))
    if len(lines) > MAX_UPSELL_LINES:
        raise UpsellError(gettext("Maximaal %(max)s regels per keer.") % {"max": MAX_UPSELL_LINES})

    order: Order | None = (
        Order.objects.for_tenant(tenant)
        .filter(pk=order_id, fulfilment_type__in=fulfilment_types)
        .first()
    )
    if order is None:
        raise UpsellError(gettext("Onbekende bestelling."))

    service = OrderEditService()
    with transaction.atomic():
        # tenant-unscoped: order.pk komt uit de voorafgaande for_tenant(tenant)-lookup in deze service.
        locked: Order = Order.objects.select_for_update().get(pk=order.pk)
        _check_upsellable(locked, fulfilment_types)

        # Idempotent: zelfde key al verwerkt (dubbelklik/netwerk-retry) ->
        # bestaande staat teruggeven, niets opnieuw toevoegen of boeken.
        if _upsell_already_processed(tenant, locked, idempotency_key):
            logger.info(
                "kassa_upsell_idempotent_retry", order_id=locked.pk, key=str(idempotency_key)
            )
            return _response(locked, created=False)

        before = {
            line.pk: (line.quantity, line.total_price or _ZERO, line.total_tax or _ZERO)
            for line in locked.lines.all()
        }

        # Het kassa-plafond geldt ook voor een vrije upsell-regel (anti-vingerfout).
        from kassa.models import KassaSettings
        from kassa.services.checkout import effective_free_amount_cap

        cap = effective_free_amount_cap(KassaSettings.objects.filter(tenant=tenant).first())

        for line in lines:
            if line.get("free_amount") is not None:
                service.add_free_order_line(
                    locked,
                    free_amount=line["free_amount"],
                    preset_id=line.get("preset_id"),
                    vat_category_id=line.get("vat_category_id"),
                    description=line.get("description", ""),
                    quantity=int(line.get("quantity", 1)),
                    actor_user=actor,
                    actor_type=ActorType.STAFF,
                    amount_cap=cap,
                )
            else:
                service.add_order_line(
                    locked,
                    int(line["product_id"]),
                    int(line["quantity"]),
                    actor_user=actor,
                    actor_type=ActorType.STAFF,
                    selected_option_ids=list(line.get("selected_option_ids", [])),
                    keuzes=_keuzes(line),
                )

        added = _delta_lines(locked, before)
        log_kassa_upsell(
            locked,
            idempotency_key=str(idempotency_key),
            lines=[_upsell_audit_entry(line) for line in lines],
            new_total=locked.total,
            actor_user=actor,
        )
        # Dagomzet-reparatie binnen dezelfde transactie: alles-of-niets, en de
        # regels zijn opgeslagen voor de aanroep (contract van de hook).
        handle_order_lines_added_for_daily_revenue(locked, added)

    logger.info(
        "kassa_upsell_added",
        order_id=locked.pk,
        line_count=len(lines),
        new_total=str(locked.total),
    )
    return _response(locked, created=True)
