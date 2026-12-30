"""Een gesplitste toonbankverkoop: een tijdelijke rekening op het tafelpad.

De toonbank kent geen "half betaald": daar ontstaat de bestelling en is hij meteen
voldaan. Wie splitst krijgt daarom een tijdelijke tafel (``Table.is_balie``) met de
naam "Balie 14:32". Alle betaalwegen, de grendels tegen dubbel innen en het afronden
via de webhook zijn die van een tafel. De rekening staat in "Open tafels" en bij het
dagafsluiten, maar nooit op de plattegrond.

Loopt de klant na een deel weg, dan geeft :func:`geef_terug` het betaalde deel contant
terug en vervalt de verkoop. Retourpinnen doet de kassa niet (keuze eigenaar 3 dec 2026).

Een vrije balierekening bestaat nergens meer op een scherm en wordt opgeruimd zodra de
volgende opent; zo hoeft geen enkel afrondpad van een tafel er iets van te weten.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone
from django.utils.translation import gettext

from core.constants import GIFT_VOUCHER_METHOD
from core.services.activity_log import log_activity
from kassa.models import KassaSettings, Table
from kassa.models_kaslade import BetalingKaslade, la_voor_toestel
from kassa.services.checkout import effective_free_amount_cap
from kassa.services.kassa_korting import (
    KassaKorting,
    apply_kassa_korting,
    prepare_kassa_korting,
)
from kassa.services.tafelplan import (
    _TARGET_TYPE,
    TableError,
    _is_afrekenbaar,
    _lock_table,
    _weiger_bij_geld_onderweg,
)
from kassa.services.verkoper import markeer_verkoper
from orders.models import Order, OrderLine
from orders.services.contant_teruggave import boek_contante_teruggave
from orders.services.counter_order import create_counter_order, find_existing_counter_order
from orders.services.order_status import InvalidTransitionError, OrderStatusService
from payments.models import Refund
from payments.services_terminal import cancel_orphan_pos_payments
from vouchers.services.restore import restore_vouchers_for_order

if TYPE_CHECKING:
    from uuid import UUID

    from django.contrib.auth.models import User

    from core.models import Tenant
    from kassa.models import KassaTrustedDevice
    from orders.services.losse_bon import LosseBon

NUL = Decimal("0.00")


def list_balie(*, tenant: Tenant) -> list[Table]:
    """De balierekeningen waar nog iets op openstaat, zelfde prefetch als ``list_tables``."""
    return list(
        Table.objects.for_tenant(tenant)
        .filter(is_balie=True, current_order__isnull=False)
        .select_related("current_order")
        .prefetch_related(
            Prefetch("current_order__lines", queryset=OrderLine.objects.select_related("product")),
            "current_order__payments",
        )
    )


def _vrije_naam(tenant: Tenant) -> str:
    """ "Balie 14:32", met een volgnummer als die minuut al bezet is."""
    basis = gettext("Balie %(tijd)s") % {"tijd": timezone.localtime().strftime("%H:%M")}
    bezet = set(
        Table.objects.for_tenant(tenant)
        .filter(naam__startswith=basis)
        .values_list("naam", flat=True)
    )
    naam, nummer = basis, 2
    while naam in bezet:
        naam, nummer = f"{basis} ({nummer})", nummer + 1
    return naam


def open_balierekening(
    *,
    tenant: Tenant,
    actor: User,
    lines: list[dict[str, Any]],
    idempotency_key: UUID,
    receipt_email: str = "",
    losse_bon: LosseBon | None = None,
    korting: KassaKorting | None = None,
    toestel: KassaTrustedDevice | None = None,
) -> Table:
    """Zet het mandje op een tijdelijke balierekening; er is nog niets betaald.

    Idempotent op ``idempotency_key``: een dubbele tik geeft dezelfde rekening terug.
    Een bedrag van nul of minder weigert: daar valt niets te splitsen.
    """
    bestaand = find_existing_counter_order(tenant=tenant, idempotency_key=idempotency_key)
    if bestaand is not None:
        lopend: Table | None = (
            Table.objects.for_tenant(tenant).filter(current_order=bestaand).first()
        )
        if lopend is None:
            raise TableError(gettext("Deze verkoop is al afgerond."))
        return lopend

    cap = effective_free_amount_cap(KassaSettings.objects.filter(tenant=tenant).first())
    voorbereid = prepare_kassa_korting(tenant, korting, payment_method="not_paid")

    def _na_aanmaken(order: Order) -> None:
        apply_kassa_korting(order, voorbereid, user=actor)
        markeer_verkoper(order, actor, toestel)

    with transaction.atomic():
        Table.objects.for_tenant(tenant).filter(is_balie=True, current_order__isnull=True).delete()
        order = create_counter_order(
            tenant=tenant,
            lines=lines,
            idempotency_key=idempotency_key,
            payment_method="not_paid",
            receipt_email=receipt_email,
            free_amount_cap=cap,
            losse_bon=losse_bon,
            promo=voorbereid.promo,
            na_aanmaken=_na_aanmaken,
        )
        if order.total is None or order.total <= 0:
            raise TableError(gettext("Er valt niets te splitsen."))
        # tenant-unscoped: eigen order, net binnen deze tenant aangemaakt
        Order.objects.filter(pk=order.pk).update(at_open_table=True)
        tafel = Table.objects.create(
            tenant=tenant,
            naam=_vrije_naam(tenant),
            is_balie=True,
            current_order=order,
            last_order_at=timezone.now(),
        )
        log_activity(
            tenant=tenant,
            actor=actor,
            action="balierekening_geopend",
            target_type=_TARGET_TYPE,
            target_id=tafel.pk,
            target_label=f"{tafel.naam} ({order.order_number})",
        )
    return tafel


def geef_terug(
    *,
    tenant: Tenant,
    actor: User,
    table_id: int,
    bedrag: Decimal,
    toestel: KassaTrustedDevice | None = None,
) -> Decimal:
    """Geef alles wat betaald is contant terug en laat de verkoop vervallen.

    Geeft het contant terug te geven bedrag: wat met een cadeaubon betaald was gaat terug op
    de bon en zit daar niet in.

    ``bedrag`` is wat de kassier op het scherm zag; wijkt dat af van wat er werkelijk
    betaald is, dan weigert het (er kwam net een betaling binnen). Per betaling ontstaat
    een contante ``Refund``, zodat de kastelling het geld uit de kassalade telt. Ook zonder
    betaling bruikbaar: dan vervalt alleen de verkoop.

    Raises:
        TableError: geen balierekening, al afgerond, geld onderweg of een ander bedrag.
    """
    with transaction.atomic():
        tafel = _lock_table(tenant=tenant, table_id=table_id)
        if not tafel.is_balie or tafel.current_order_id is None:
            raise TableError(gettext("Dit is geen open balierekening."))
        # tenant-unscoped: de order van deze tenant-gescoopte, gelockte rekening
        order: Order = Order.objects.select_for_update().get(pk=tafel.current_order_id)
        if not _is_afrekenbaar(order):
            raise TableError(gettext("Deze verkoop is al afgerond."))
        _weiger_bij_geld_onderweg(table=tafel, order=order)
        if order.amount_paid != bedrag:
            raise TableError(
                gettext("%(naam)s is intussen veranderd; open de tafel opnieuw.")
                % {"naam": tafel.naam}
            )
        # Eerst het bondeel terug op de bon: dat is geen geld uit de kassalade.
        op_de_bon = (
            restore_vouchers_for_order(order, actor)
            if tenant.gift_vouchers_in_use
            else Decimal("0.00")
        )
        # Vóór de teruggaven: een pin-, QR- of bitcoindeel schuift van zijn tussenrekening naar de kas.
        boek_contante_teruggave(order, kaslade=la_voor_toestel(toestel) if toestel else None)
        for payment in order.payments.filter(status="paid").exclude(method=GIFT_VOUCHER_METHOD):
            Refund.objects.create(
                payment=payment,
                mollie_refund_id=None,
                amount=payment.amount,
                status=Refund.STATUS_REFUNDED,
                reason="kassa: gesplitste verkoop niet afgemaakt",
                metadata={"method": "contant"},
            )
            if toestel is not None:
                # Het geld komt uit de kassalade van dit toestel, ook bij een pindeel.
                BetalingKaslade.objects.get_or_create(
                    payment=payment, tenant=tenant, defaults={"kaslade": la_voor_toestel(toestel)}
                )
        order.cancellation_reason = "Gesplitste verkoop niet afgemaakt"
        order.save(update_fields=["cancellation_reason", "updated_at"])
        try:
            if order.status == "failed":
                # "Eerst betalen" na een geweigerde pin: mislukt mag niet rechtstreeks naar
                # geannuleerd; eerst terug naar open, anders zit een bondeel vast (punt 9).
                OrderStatusService().transition(
                    order, "pending", actor=actor, via="kassa", notify_customer=False
                )
            OrderStatusService().transition(
                order,
                "cancelled",
                actor=actor,
                via="kassa",
                reason=order.cancellation_reason,
                notify_customer=False,
            )
        except InvalidTransitionError as exc:
            raise TableError(gettext("Deze verkoop is al afgerond.")) from exc
        cancel_orphan_pos_payments(order)
        # tenant-unscoped: de order van deze tenant-gescoopte rekening
        Order.objects.filter(pk=order.pk).update(at_open_table=False)
        log_activity(
            tenant=tenant,
            actor=actor,
            action="balierekening_teruggegeven",
            target_type=_TARGET_TYPE,
            target_id=tafel.pk,
            target_label=f"{tafel.naam} ({order.order_number}, EUR {bedrag})",
        )
        tafel.delete()
    return bedrag - op_de_bon
