"""Inwisselen: een cadeaubon betaalt (een deel van) een bestelling.

Inwisselen is een betaling, geen korting: er ontstaat een ``Payment`` met methode
``cadeaubon`` en het saldo van de bon daalt met hetzelfde bedrag, in één transactie en met
een mutatie als bewijs. De boeking (dagomzet per betaling) pakt die betaling vanzelf op.

Waarheids-contract (fail-closed, onder rijslot op bestelling én bon):

- Alleen een bon van déze bakkerij met saldo, niet geblokkeerd en niet verlopen. Een bon
  van een andere bakkerij is gewoon onbekend.
- Nooit meer dan het saldo en nooit meer dan er op de bestelling openstaat.
- Een bestelling waarin zelf een cadeaubon verkocht wordt, kan niet met een bon betaald
  worden (anders verhuist tegoed van bon naar bon zonder dat er geld binnenkomt).
- De betaling die het openstaande bedrag op nul brengt zet ``Order.payment_method``; is dat
  de bon, dan wordt het ``cadeaubon``. Afronden (status) doet de aanroeper.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import formats, timezone
from django.utils.translation import gettext, gettext_noop

from core.constants import GIFT_VOUCHER_METHOD
from core.services.activity_log import log_activity
from vouchers.models import GiftVoucher, GiftVoucherMutation
from vouchers.services.codes import find_voucher
from vouchers.services.issuance import has_voucher_line, package_books_vouchers
from vouchers.services.single_purpose import booking_ready, rate_label, room_at_rate

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from core.models import Tenant
    from orders.models import Order
    from payments.models import Payment

VOUCHER_UNKNOWN = gettext_noop("Deze code kennen we niet. Controleer de code op de bon.")
VOUCHER_EMPTY = gettext_noop("Deze bon is leeg.")
VOUCHER_EXPIRED = gettext_noop("Deze bon was geldig tot %(datum)s.")
VOUCHER_BLOCKED = gettext_noop("Deze bon is geblokkeerd. Vraag de eigenaar.")
VOUCHER_DISABLED = gettext_noop("Cadeaubonnen staan uit voor deze zaak.")
VOUCHER_NO_PACKAGE = gettext_noop(
    "Cadeaubonnen kunnen nog niet met dit boekhoudpakket. Zet cadeaubonnen uit of vraag MadeFlow."
)
VOUCHER_BUYS_VOUCHER = gettext_noop("Een cadeaubon koop je niet met een cadeaubon.")
VOUCHER_NOTHING_OPEN = gettext_noop("Er staat niets meer open op deze bestelling.")
VOUCHER_AMOUNT = gettext_noop("Het bedrag van de bon moet groter dan nul zijn.")
VOUCHER_OVER_BALANCE = gettext_noop("Op deze bon staat nog € %(saldo)s. Meer kan er niet af.")
VOUCHER_OVER_ORDER = gettext_noop("Er staat nog € %(saldo)s open. Meer kan niet met de bon.")

VOUCHER_SINGLE_NOT_YET = gettext_noop(
    "Deze bon geldt alleen voor producten met %(tarief)s btw en kan nog niet ingewisseld "
    "worden. Vraag MadeFlow."
)
VOUCHER_SINGLE_NOTHING = gettext_noop(
    "Deze bon geldt alleen voor producten met %(tarief)s btw. Daarvan staat niets open."
)
VOUCHER_SINGLE_OVER = gettext_noop(
    "Deze bon geldt alleen voor producten met %(tarief)s btw. Daarvan staat nog € %(saldo)s "
    "open."
)
VOUCHER_SINGLE_BOOKED = gettext_noop(
    "Deze bestelling staat al in de dagomzet. Een bon voor één btw-tarief kan er niet meer op."
)
VOUCHER_SINGLE_INVOICE = gettext_noop(
    "Een bon voor één btw-tarief kan niet op een bestelling met factuur. Reken de bon apart af."
)


class VoucherError(ValueError):
    """Inwisselen of saldo tonen kan niet; de tekst is voor de kassamedewerker."""

    def __init__(self, message: str, **params: Any) -> None:
        self.source_message = message
        super().__init__(gettext(message) % params if params else gettext(message))


@dataclass(frozen=True)
class VoucherQuote:
    """Wat de kassa van een bon mag zien vóór het betalen."""

    balance: Decimal
    tail: str
    valid_until: date | None
    vat_rate: Decimal | None = None  # enkelvoudige bon: geldt alleen voor dit tarief
    max_amount: Decimal | None = None  # enkelvoudig, met bestelling: hooguit dit bedrag


def _single_purpose_room(order: Order, voucher: GiftVoucher) -> Decimal:
    """Wat een enkelvoudige bon op deze bestelling mag betalen; weigert wat niet kan."""
    from orders.services.vat_mode import lines_include_vat

    rate = voucher.vat_rate
    assert rate is not None
    tarief = rate_label(rate)
    if not booking_ready():
        raise VoucherError(VOUCHER_SINGLE_NOT_YET, tarief=tarief)
    if order.wants_invoice or not lines_include_vat(order, list(order.lines.all())):
        # De factuur zou de btw nog eens rekenen; de dagomzet kan het bondeel alleen incl. aftrekken.
        raise VoucherError(VOUCHER_SINGLE_INVOICE)
    if order.daily_revenue_id is not None:
        # De dagomzet kan het bondeel alleen aftrekken zolang de bestelling er nog niet in staat.
        raise VoucherError(VOUCHER_SINGLE_BOOKED)
    room = room_at_rate(order, rate)
    if room <= 0:
        raise VoucherError(VOUCHER_SINGLE_NOTHING, tarief=tarief)
    return room


@dataclass(frozen=True)
class Redemption:
    payment: Payment
    voucher: GiftVoucher
    balance: Decimal  # wat er na het inwisselen nog op de bon staat
    settled: bool  # de bestelling is hiermee helemaal betaald


def _euro(amount: Decimal) -> str:
    return f"{amount:.2f}".replace(".", ",")


def _usable(tenant: Tenant, code: object, *, lock: bool) -> GiftVoucher:
    """De bon bij deze code als ermee betaald kan worden, anders de reden als fout."""
    if not tenant.gift_vouchers_enabled:
        raise VoucherError(VOUCHER_DISABLED)
    if not package_books_vouchers(tenant):
        # Pakket gekoppeld nadat cadeaubonnen aan gingen: de bonbetaling zou verkeerd boeken.
        raise VoucherError(VOUCHER_NO_PACKAGE)
    voucher = find_voucher(tenant, code, lock=lock)
    if voucher is None:
        raise VoucherError(VOUCHER_UNKNOWN)
    if voucher.blocked_at is not None:
        raise VoucherError(VOUCHER_BLOCKED)
    if voucher.valid_until is not None and voucher.is_expired():
        raise VoucherError(VOUCHER_EXPIRED, datum=formats.date_format(voucher.valid_until, "j F Y"))
    if voucher.balance <= 0:
        raise VoucherError(VOUCHER_EMPTY)
    return voucher


def quote_voucher(tenant: Tenant, code: object, order: Order | None = None) -> VoucherQuote:
    """Saldo van een bon voor het kassascherm. Read-only; inwisselen toetst opnieuw onder slot.

    Met ``order`` krijgt een enkelvoudige bon ook ``max_amount``: wat hij op die bestelling mag
    betalen (alleen regels van zijn tarief).

    Raises:
        VoucherError: onbekend, geblokkeerd, verlopen, leeg, of cadeaubonnen staan uit; een
            enkelvoudige bon die op deze bestelling niets kan betalen.
    """
    voucher = _usable(tenant, code, lock=False)
    max_amount = None
    if voucher.vat_rate is not None:
        if not booking_ready():
            raise VoucherError(VOUCHER_SINGLE_NOT_YET, tarief=rate_label(voucher.vat_rate))
        if order is not None:
            max_amount = min(voucher.balance, _single_purpose_room(order, voucher))
    return VoucherQuote(
        balance=voucher.balance,
        tail=voucher.code_tail,
        valid_until=voucher.valid_until,
        vat_rate=voucher.vat_rate,
        max_amount=max_amount,
    )


@transaction.atomic
def redeem_voucher(
    *,
    order: Order,
    code: object,
    amount: Decimal | None = None,
    actor: AbstractBaseUser | AnonymousUser | None = None,
) -> Redemption:
    """Betaal (een deel van) ``order`` met de bon. Zonder ``amount``: zoveel als kan.

    Raises:
        VoucherError: zie het waarheids-contract in de module-docstring.
    """
    from orders.models import Order as OrderModel
    from orders.services.bijbetaling_boeking import boek_bijbetaling
    from payments.models import Payment as PaymentModel
    from promotions.services.policy import SatsOrderBitcoinOnly, refuse_non_bitcoin_payment

    tenant = order.tenant
    # Vaste volgorde van sloten (bestelling, dan bon) tegen een deadlock tussen twee kassa's.
    locked = OrderModel.objects.select_for_update().get(pk=order.pk, tenant=tenant)
    voucher = _usable(tenant, code, lock=True)
    try:
        refuse_non_bitcoin_payment(locked)
    except SatsOrderBitcoinOnly as exc:
        raise VoucherError(str(exc)) from exc
    if has_voucher_line(locked):
        raise VoucherError(VOUCHER_BUYS_VOUCHER)
    outstanding = locked.outstanding_balance
    if outstanding <= 0:
        raise VoucherError(VOUCHER_NOTHING_OPEN)
    room = None if voucher.vat_rate is None else _single_purpose_room(locked, voucher)
    if amount is None:
        amount = min(voucher.balance, outstanding, room if room is not None else outstanding)
    if amount <= 0:
        raise VoucherError(VOUCHER_AMOUNT)
    if amount > voucher.balance:
        raise VoucherError(VOUCHER_OVER_BALANCE, saldo=_euro(voucher.balance))
    if amount > outstanding:
        raise VoucherError(VOUCHER_OVER_ORDER, saldo=_euro(outstanding))
    if room is not None and amount > room:
        assert voucher.vat_rate is not None
        raise VoucherError(
            VOUCHER_SINGLE_OVER, tarief=rate_label(voucher.vat_rate), saldo=_euro(room)
        )

    payment: Payment = PaymentModel.objects.create(
        order=locked,
        method=GIFT_VOUCHER_METHOD,
        amount=amount,
        status="paid",
        paid_at=timezone.now(),
    )
    voucher.balance -= amount
    voucher.save(update_fields=["balance"])
    GiftVoucherMutation.objects.create(
        tenant=tenant,
        voucher=voucher,
        kind=GiftVoucherMutation.Kind.REDEEM,
        amount=amount,
        order=locked,
        payment=payment,
        actor=actor if isinstance(actor, get_user_model()) else None,
    )
    boek_bijbetaling(locked, payment)
    settled = locked.outstanding_balance <= 0
    if settled:
        locked.payment_method = GIFT_VOUCHER_METHOD
        locked.save(update_fields=["payment_method", "updated_at"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="gift_voucher_redeemed",
        target_type="gift_voucher",
        target_id=voucher.pk,
        target_label=str(voucher),
        changes={
            "amount": str(amount),
            "balance": str(voucher.balance),
            "order": locked.order_number or str(locked.pk),
        },
    )
    return Redemption(payment=payment, voucher=voucher, balance=voucher.balance, settled=settled)
