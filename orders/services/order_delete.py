"""Definitief verwijderen van een ongeboekte bestelling door de eigenaar van de bakkerij."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.core.exceptions import PermissionDenied
from django.db import models, transaction
from django.db.models import ProtectedError

from core.models import TenantStaff
from core.services.activity_log import geen_audit
from orders.models import Order
from orders.services.accounting_entries import (
    HOLD_FREE,
    daily_revenue_hold_state,
    lock_daily_revenues,
)
from orders.services.daily_revenue import lock_revenue_run
from orders.services.daily_revenue_correction import handle_order_cancellation_for_daily_revenue
from site_settings.models import BakerySettings

if TYPE_CHECKING:
    from django.db.models import QuerySet

    from core.models import Tenant

_LANDCODE = "NP"
_NIET_BESCHIKBAAR = "Deze regel is niet beschikbaar voor deze bakkerij."


# Beschermde relaties in gewone taal. De namen komen uit het model zelf, dus een relatie
# die later wordt toegevoegd verschijnt automatisch; zonder label valt hij terug op de
# verbose_name van het model.
_RELATIE_LABELS: dict[str, str] = {
    "gift_grant": "een cadeaubon",
    "promo_redemption": "een ingewisselde actiecode",
    "herroepingen": "een herroeping",
    "retouren": "een retour",
    "label_voor_retour": "een retourlabel",
    "recurring_schedules": "een vaste bestelling die deze regel als voorbeeld gebruikt",
    "zendingen": "een verzending",
}


def _protect_relaties() -> list[tuple[str, str, bool]]:
    """``(accessor, label, is_een_op_een)`` per PROTECT-relatie van Order."""
    relaties: list[tuple[str, str, bool]] = []
    for rel in Order._meta.related_objects:
        if rel.field.remote_field.on_delete is not models.PROTECT:
            continue
        naam = rel.get_accessor_name() or ""
        model = rel.related_model
        # related_model is in de stubs ook ``Literal["self"]``; dat kan hier niet voorkomen
        # (Order verwijst niet met PROTECT naar zichzelf), maar de narrowing houdt mypy mee.
        verbose = str(model._meta.verbose_name) if isinstance(model, type) else naam
        label = _RELATIE_LABELS.get(naam) or verbose.replace("_", " ")
        relaties.append((naam, label, bool(rel.one_to_one)))
    return relaties


def beschermde_relaties() -> list[tuple[str, str]]:
    """De beschermde relaties van een bestelling als ``(accessor, label)``.

    Afgeleid uit ``Order._meta``, niet uit een handmatige lijst, zodat een nieuwe
    PROTECT-relatie niet buiten de poort kan vallen.
    """
    return [(naam, label) for naam, label, _een_op_een in _protect_relaties()]


def _check_betalingen(order: Order) -> tuple[bool, str]:
    if order.payment_link_url or order.mollie_payment_link_id or order.pending_payment_id:
        return False, "Aan deze bestelling hangt nog een betaalverzoek."
    if order.payment_method in ("pin", "ccv", "cadeaubon") or (
        order.total and order.mollie_voldaan_zonder_payment
    ):
        return False, "Deze bestelling heeft een externe betaling."
    if order.payments.filter(refunds__isnull=False).exists():
        return False, "Aan deze bestelling hangt een terugbetaling."
    for betaling in order.payments.all():
        if betaling.status in ("failed", "cancelled", "expired"):
            continue
        if betaling.status != "paid" or betaling.method != "contant":
            return False, "Deze bestelling heeft een lopende of externe betaling."
    return True, ""


def _check_boeking(order: Order) -> tuple[bool, str]:
    if order.daily_revenue_id is not None:
        dag = order.daily_revenue
        if (
            dag is None
            or dag.tenant_id != order.tenant_id
            or dag.accounting_external_id
            or dag.accounting_synced_at
            or dag.accounting_sent_vat
            or dag.accounting_sync_attempts
            or dag.accounting_payment_synced_at
            or dag.accounting_payment_external_ids
            or dag.accounting_payment_attempts
            or dag.is_correction
            or dag.sync_logs.exists()
            or daily_revenue_hold_state(dag) != HOLD_FREE
        ):
            return False, "De dagomzet ligt vast of de overdracht is al begonnen."
    if order.daily_revenue_corrections.exists():
        return False, (
            "Deze regel is eerder gecorrigeerd in de boekhouding. De omzet staat al in "
            "Moneybird, dus verwijderen zou het spoor breken."
        )
    if order.status == "refunded" or order.refunded_at is not None:
        return False, (
            "Deze regel is terugbetaald. De correctie staat al in de boekhouding, dus hij "
            "blijft staan."
        )
    return True, ""


def _check_document(order: Order) -> tuple[bool, str]:
    if order.invoice_id is not None:
        return False, (
            "Aan deze regel hangt een factuur of creditnota. Een genummerd document mag niet "
            "zonder regel achterblijven."
        )
    return True, ""


def _check_split(order: Order) -> tuple[bool, str]:
    if order.split_parent_id is not None or order.is_split_parent or order.paid_via_split_parent:
        return False, (
            "Deze regel is gesplitst of hoort bij een gesplitste bestelling. Verwijderen zou "
            "de andere helft onverklaard laten."
        )
    return True, ""


def _check_relaties(order: Order) -> tuple[bool, str]:
    for naam, label, een_op_een in _protect_relaties():
        if een_op_een:
            bezet = hasattr(order, naam)
        else:
            bezet = getattr(order, naam).exists()
        if bezet:
            return False, f"Aan deze regel hangt {label}. Daarom kan hij niet weg."
    return True, ""


def beschikbaar_voor(tenant: Tenant) -> bool:
    """Lees de opgeslagen landinstelling zonder een standaardinstelling aan te maken."""
    return BakerySettings.objects.filter(tenant=tenant, country__iexact=_LANDCODE).exists()


def regels_voor(tenant: Tenant) -> QuerySet[Order]:
    """Pas tenant en land toe op dezelfde query die de bonnen ophaalt."""
    return Order.objects.filter(tenant=tenant, tenant__bakery_settings__country__iexact=_LANDCODE)


def mag_weg(order: Order, *, tenant: Tenant) -> tuple[bool, str]:
    """Mag deze regel hard verwijderd worden, en zo niet, waarom niet.

    Returnt ``(True, "")`` of ``(False, reden)``, waarbij de reden letterlijk op het
    scherm komt en dus in gewone taal staat. De checks lopen in de volgorde waarin ze
    het meest zeggen over de regel: eerst de betaalwijze, dan het geld, dan de boekhouding,
    dan de documenten, dan de samenhang met andere bestellingen.
    """
    if order.tenant_id != tenant.pk or not beschikbaar_voor(tenant):
        return False, _NIET_BESCHIKBAAR
    for check in (
        _check_betalingen,
        _check_boeking,
        _check_document,
        _check_split,
        _check_relaties,
    ):
        mag, reden = check(order)
        if not mag:
            return False, reden
    return True, ""


@transaction.atomic
def verwijder(order: Order, *, tenant: Tenant, eigenaar: TenantStaff) -> str:
    """Hertoets eigenaarschap, land en boekingsstatus in dezelfde transactie als de verwijdering."""
    if order.pk is None:
        raise ValueError("Deze bestelling is al verwijderd.")
    if (
        not TenantStaff.objects.select_for_update()
        .filter(
            pk=eigenaar.pk,
            user_id=eigenaar.user_id,
            user__is_active=True,
            tenant=tenant,
            is_active=True,
            role=TenantStaff.ROLE_OWNER,
        )
        .exists()
    ):
        raise PermissionDenied

    # De dagomzetrun mag geen tussentijdse selectie van een verdwijnende bestelling boeken.
    lock_revenue_run(tenant)
    try:
        actueel = regels_voor(tenant).select_for_update().get(pk=order.pk)
    except Order.DoesNotExist as exc:
        raise ValueError(_NIET_BESCHIKBAAR) from exc
    lock_daily_revenues([actueel.daily_revenue_id])
    mag, weigering = mag_weg(actueel, tenant=tenant)
    if not mag:
        raise ValueError(weigering)

    nummer = actueel.order_number or str(actueel.pk)
    try:
        # Ook de signalen voor gekoppelde bestelregels vallen binnen deze actie.
        with geen_audit():
            if actueel.daily_revenue_id is not None:
                handle_order_cancellation_for_daily_revenue(actueel, deleting_order=True)
            actueel.delete()
    except ProtectedError as exc:
        _, reden = _check_relaties(actueel)
        raise ValueError(reden or "Deze bestelling is nog ergens aan gekoppeld.") from exc
    order.pk = actueel.pk
    return nummer
