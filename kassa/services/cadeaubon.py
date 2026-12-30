"""Cadeaubon aan de kassa: saldo tonen en inwisselen op een tafel of balierekening.

Dunne schil om ``vouchers.services.redemption``. De regels over de bon (saldo, geldigheid,
bedrag) zitten daar; hier zit alleen wat bij de tafel hoort: de tafel vergrendelen, weigeren
als er nog een pin of QR loopt, en afronden zodra er niets meer openstaat. Zelfde vorm als
``split_pay_table``; een toonbankverkoop komt hier via de balierekening (zoals splitsen).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext

from core.constants import GIFT_VOUCHER_METHOD
from core.services.activity_log import log_activity
from kassa.services.tafel_voldaan import bonnen_na_voldaan
from kassa.services.tafelplan import (
    _TARGET_TYPE,
    TableError,
    _is_afrekenbaar,
    _lock_table,
    _naar_afgerond,
    _weiger_bij_geld_onderweg,
)
from kassa.services.verkoper import markeer_verkoper
from orders.models import Order
from vouchers.models import GiftVoucher
from vouchers.services.redemption import VoucherError, quote_voucher, redeem_voucher
from vouchers.services.single_purpose import rate_label

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from core.models import Tenant
    from kassa.models import KassaTrustedDevice


def cadeaubon_saldo(
    *, tenant: Tenant, code: str, table_id: int | None = None, order_id: int | None = None
) -> dict[str, Any]:
    """Wat de kassa van een bon mag zien: saldo, laatste vier tekens en tot wanneer hij geldt.

    Een bon voor één btw-tarief (enkelvoudig) geeft ``tarief`` mee, en met de open bestelling
    van ``table_id`` (of de afhaalbestelling ``order_id``) ook ``max_bedrag``: wat hij daarop
    mag betalen.

    Raises:
        VoucherError: onbekend, leeg, verlopen, geblokkeerd, of cadeaubonnen staan uit.
    """
    from kassa.models import Table

    order = None
    if table_id is not None:
        table = Table.objects.for_tenant(tenant).filter(pk=table_id).first()
        order = table.current_order if table is not None else None
    elif order_id is not None:
        order = (
            Order.objects.for_tenant(tenant).filter(pk=order_id, fulfilment_type="pickup").first()
        )
    quote = quote_voucher(tenant, code, order)
    return {
        "saldo": str(quote.balance),
        "bon": quote.tail,
        "geldig_tot": quote.valid_until.isoformat() if quote.valid_until else None,
        "tarief": rate_label(quote.vat_rate) if quote.vat_rate is not None else None,
        "max_bedrag": str(quote.max_amount) if quote.max_amount is not None else None,
    }


def wissel_cadeaubon_in(
    *,
    tenant: Tenant,
    actor: User,
    table_id: int,
    code: str,
    amount: Decimal | None = None,
    toestel: KassaTrustedDevice | None = None,
) -> dict[str, Any]:
    """Betaal (een deel van) de rekening van een tafel of balierekening met een cadeaubon.

    De betaling die het saldo op nul brengt rondt de bestelling af en geeft de tafel vrij,
    zoals een gewone deelbetaling.

    Raises:
        TableError: de tafel is vrij, de bestelling staat niet meer open of er is geld onderweg.
        VoucherError: de bon of het bedrag kan niet (zie ``redeem_voucher``).
    """
    with transaction.atomic():
        table = _lock_table(tenant=tenant, table_id=table_id)
        order = table.current_order
        if order is None:
            raise TableError(
                gettext("%(naam)s is vrij; er valt niets af te rekenen.") % {"naam": table.naam}
            )
        if not _is_afrekenbaar(order):
            raise TableError(
                gettext("De bestelling van %(naam)s staat niet meer open.") % {"naam": table.naam}
            )
        _weiger_bij_geld_onderweg(table=table, order=order)

        uitkomst = redeem_voucher(order=order, code=code, amount=amount, actor=actor)

        order.refresh_from_db()
        rest = order.outstanding_balance
        klaar = rest <= 0
        if klaar:
            # tenant-unscoped: de order van deze tenant-gescoopte tafel
            Order.objects.filter(pk=order.pk).update(at_open_table=False)
            _naar_afgerond(order)
            table.current_order = None
            table.last_order_at = None
            table.save(update_fields=["current_order", "last_order_at", "updated_at"])
        log_activity(
            tenant=tenant,
            actor=actor,
            action="tafel_deelbetaling" if not klaar else "tafel_afgerekend",
            target_type=_TARGET_TYPE,
            target_id=table.pk,
            target_label=(
                f"{table.naam} ({order.order_number}, cadeaubon, EUR {uitkomst.payment.amount}"
                f"{', rest EUR ' + str(rest) if not klaar else ''})"
            ),
        )
    if klaar:
        markeer_verkoper(order, actor, toestel)
        bonnen_na_voldaan(table=table, order=order, actor=actor, toestel=toestel, contant=False)
    return {
        "order_id": order.pk,
        "betaald": str(uitkomst.payment.amount),
        "openstaand": str(rest),
        "klaar": klaar,
        "bon": uitkomst.voucher.code_tail,
        "bon_saldo": str(uitkomst.balance),
    }


def wissel_cadeaubon_in_bij_afhalen(
    *,
    tenant: Tenant,
    actor: User,
    order_id: int,
    code: str,
    amount: Decimal | None = None,
) -> dict[str, Any]:
    """Betaal (een deel van) een afhaalbestelling met een cadeaubon.

    Dekt de bon alles, dan is de bestelling meteen afgehaald (zoals contant afrekenen bij
    Afhalen); anders blijft hij klaarstaan met de rest. Een volgende pin- of contante betaling
    zet de betaalwijze (``settle_pickup``).

    Raises:
        PickupSettleError: onbekend bij deze bakkerij, niet meer open of geld onderweg.
        VoucherError: de bon of het bedrag kan niet (zie ``redeem_voucher``).
    """
    from kassa.services.pickup import PickupSettleError
    from kassa.services.tafel_betalen import lopende_betaling_naam
    from kassa.services.tafelplan import NIET_AFREKENBAAR
    from orders.services.audit import log_kassa_pickup_settle
    from orders.services.order_status import OrderStatusService

    with transaction.atomic():
        order = (
            Order.objects.for_tenant(tenant)
            .select_for_update()
            .filter(pk=order_id, fulfilment_type="pickup")
            .first()
        )
        if order is None:
            raise PickupSettleError(gettext("Bestelling niet gevonden."))
        if order.status in NIET_AFREKENBAAR:
            raise PickupSettleError(gettext("Deze bestelling staat niet meer open."))
        lopend = lopende_betaling_naam(order)
        if lopend is not None:
            raise PickupSettleError(
                gettext("Er loopt een %(betaling)s; wacht die af of breek hem af.")
                % {"betaling": lopend}
            )
        uitkomst = redeem_voucher(order=order, code=code, amount=amount, actor=actor)
        order.refresh_from_db()
        rest = order.outstanding_balance
        klaar = rest <= 0
        if klaar:
            OrderStatusService().transition(
                order, "completed", via="kassa", reason="Afgehaald aan de kassa"
            )
        log_kassa_pickup_settle(
            order,
            kassa_action="settle_and_pickup" if klaar else "deelbetaling",
            method=GIFT_VOUCHER_METHOD,
            total=uitkomst.payment.amount,
            actor_user=actor,
        )
    return {
        "order_id": order.pk,
        "betaald": str(uitkomst.payment.amount),
        "openstaand": str(max(rest, Decimal("0.00"))),
        "klaar": klaar,
        "bon": uitkomst.voucher.code_tail,
        "bon_saldo": str(uitkomst.balance),
    }


def bonregels_voor_kassa(tenant: Tenant) -> dict[str, list[int]]:
    """Welke producten en vrije-verkoopknoppen een cadeaubon zijn, voor het kassascherm.

    Het scherm weigert daarmee een bon offline te verkopen: zonder verbinding ontstaat er geen
    code. Ruim gekozen (elk product in een categorie met ``tegoedbon``); de server blijft de
    waarheid. Leeg, zonder query, als cadeaubonnen uit staan.
    """
    if not tenant.gift_vouchers_enabled:
        return {"producten": [], "knoppen": []}
    from core.constants import GIFT_VOUCHER_LEDGER_CATEGORY
    from orders.models import FreeLinePreset
    from products.models import Product

    producten = (
        Product.objects.for_tenant(tenant)
        .filter(
            Q(categories__ledger_category=GIFT_VOUCHER_LEDGER_CATEGORY)
            | Q(parent__categories__ledger_category=GIFT_VOUCHER_LEDGER_CATEGORY)
        )
        .values_list("pk", flat=True)
        .distinct()
    )
    knoppen = FreeLinePreset.objects.for_tenant(tenant).filter(
        ledger_category=GIFT_VOUCHER_LEDGER_CATEGORY
    )
    return {"producten": list(producten), "knoppen": list(knoppen.values_list("pk", flat=True))}


#: Hoe lang na de verkoop de kassa de code van een verkochte bon nog mag tonen of herdrukken.
CODE_TONEN_UREN = 24


def kassaverkoop_met_bon(*, tenant: Tenant, order_id: int) -> Order | None:
    """De bestelling als de kassa er de boncode van mag tonen: eigen kassaverkoop, pas gedaan.

    Niet voor webshopbestellingen (die koper kreeg de code per mail) en niet voor oude verkopen:
    de code is geld, en een kassamedewerker hoeft niet door alle bonnen te kunnen bladeren.
    """
    if not tenant.gift_vouchers_enabled:
        return None
    grens = timezone.now() - timedelta(hours=CODE_TONEN_UREN)
    order: Order | None = (
        Order.objects.for_tenant(tenant)
        .filter(pk=order_id, fulfilment_type="counter", order_date__gte=grens)
        .first()
    )
    return order


def verkochte_bonnen(
    *, tenant: Tenant, order_id: int, actor: User | None = None
) -> list[dict[str, Any]]:
    """De cadeaubonnen die in deze kassaverkoop verkocht zijn, met hun code, voor het kassascherm.

    Alleen een eigen kassaverkoop van de laatste 24 uur (``kassaverkoop_met_bon``); anders een
    lege lijst. Elke keer dat er een code getoond wordt, staat dat in het logboek, met wie en
    alleen de laatste vier tekens.
    """
    order = kassaverkoop_met_bon(tenant=tenant, order_id=order_id)
    if order is None:
        return []
    bonnen = list(
        GiftVoucher.objects.filter(tenant=tenant, order_line__order=order).order_by(
            "order_line_id", "sequence"
        )
    )
    if bonnen:
        log_activity(
            tenant=tenant,
            actor=actor,
            action="gift_voucher_code_shown",
            target_type="order",
            target_id=order.pk,
            target_label=order.order_number or "",
            changes={"bonnen": [f"...{bon.code_tail}" for bon in bonnen]},
        )
    return [
        {
            "code": bon.code,
            "bedrag": str(bon.initial_amount),
            "geldig_tot": bon.valid_until.isoformat() if bon.valid_until else None,
        }
        for bon in bonnen
    ]


__all__ = [
    "VoucherError",
    "bonregels_voor_kassa",
    "cadeaubon_saldo",
    "kassaverkoop_met_bon",
    "verkochte_bonnen",
    "wissel_cadeaubon_in",
    "wissel_cadeaubon_in_bij_afhalen",
]
