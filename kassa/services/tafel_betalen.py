"""QR en Bitcoin op een lopende tafel: dezelfde betaalwijzen als aan de toonbank.

Aparte module omdat ``tafelplan.py`` tegen zijn bestandsbudget zit (ADR-0007) en
omdat hier een val zit die het waard is om op een eigen plek te bewaken.

**De val (de reden dat dit geen kopie van het afhaal-pad is).** De afhaal-services
zetten ``Order.kassa_settle_on_payment``. De webhook geeft dat afhaal-pad voorrang
(``payments/services.py``) en ``finalize_kassa_pickup_after_payment`` controleert
geen ``fulfilment_type``. Een tafel-order met die marker zou dus als "afgehaald"
op ``completed`` gezet worden, waarna ``finish_table_after_payment`` overgeslagen
wordt: de tafel blijft bezet, de methode blijft ``not_paid``, en de verkoop valt
buiten de dagomzet. Deze services zetten de marker daarom nooit. Het afrondpad van
een tafel is het counter-pad: ``processing`` -> ``finalize_counter_order_after_payment``
-> ``finish_table_after_payment``.

Verder gelden dezelfde regels als bij pin aan tafel: rekenen over het OPENSTAANDE
saldo (niet ``order.total``, anders betaalt een gast na een splitsing te veel), de
order blijft ``not_paid`` en de tafel bezet tot de webhook binnen is, en een
afgebroken betaling laat de tafel gewoon staan.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils.translation import gettext, pgettext

from core.logging import get_logger
from core.services.activity_log import log_activity
from kassa.services.tafelplan import (
    _TARGET_TYPE,
    TableError,
    _is_afrekenbaar,
    _lock_table_lezend,
)

logger = get_logger(__name__)


if TYPE_CHECKING:
    from decimal import Decimal

    from django.contrib.auth.models import User

    from core.models import Tenant
    from kassa.models import Table
    from orders.models import Order
    from payments.models import Payment


def deelbedrag(openstaand: Decimal, amount: Decimal | None) -> Decimal:
    """Het te innen bedrag: alles wat openstaat, of het gevraagde deel daarvan.

    Fail-closed vangnet naast de serializer: nul, negatief of meer dan het saldo weigert.
    """
    if amount is None:
        return openstaand
    if amount <= 0:
        raise TableError(gettext("Een deelbetaling moet groter dan nul zijn."))
    if amount > openstaand:
        raise TableError(
            gettext("Bedrag %(bedrag)s is meer dan het openstaand saldo %(saldo)s.")
            % {"bedrag": amount, "saldo": openstaand}
        )
    return amount


def _weiger_ander_bedrag(*, table: Table, lopend: Payment, bedrag: Decimal, weg: str) -> None:
    """Een lopende code hergebruiken mag alleen voor hetzelfde bedrag."""
    if lopend.amount != bedrag:
        raise TableError(
            gettext("Er loopt al een %(betaling)s op %(naam)s; breek die eerst af.")
            % {"betaling": _weg_naam(weg), "naam": table.naam}
        )


def _te_betalen_order(*, tenant: Tenant, table_id: int) -> tuple[Table, Order, Any]:
    """De tafel, zijn bestelling en wat er nog openstaat, of ``TableError``.

    Fail-closed vangnet dat alle vier de start/afbreek-functies delen: een vrije
    tafel, een bestelling die niet meer open staat en een al voldane rekening
    weigeren allemaal.
    """
    table = _lock_table_lezend(tenant=tenant, table_id=table_id)
    order = table.current_order
    if order is None:
        raise TableError(
            gettext("%(naam)s is vrij; er valt niets af te rekenen.") % {"naam": table.naam}
        )
    if not _is_afrekenbaar(order):
        raise TableError(
            gettext("De bestelling van %(naam)s staat niet meer open.") % {"naam": table.naam}
        )
    openstaand = order.outstanding_balance
    if openstaand <= 0:
        raise TableError(gettext("De rekening van %(naam)s is al voldaan.") % {"naam": table.naam})
    return table, order, openstaand


# De drie wegen waarlangs een tafel betaald kan worden. Ze zijn niet aan een veld
# te herkennen: een pinbetaling heeft OOK een mollie_payment_id, want hij loopt
# via Mollie Point of Sale. Vandaar deze classificatie op een plek.
PIN, QR, BITCOIN = "pin", "qr", "bitcoin"


def _weg_naam(weg: str) -> str:
    """De naam van de betaalweg in een zin, in de taal van de medewerker."""
    if weg == PIN:
        return pgettext("betaalweg in zin", "pinbetaling")
    if weg == QR:
        return pgettext("betaalweg in zin", "online betaling")
    return pgettext("betaalweg in zin", "bitcoin-betaling")


def _levende_betalingen(order: Order) -> QuerySet[Payment]:
    """De betalingen waarop nog echt geld kan binnenkomen.

    Pending alleen is te grof, om twee redenen.

    Een opzijgezette pinpoging (``pos_set_aside_at``) blijft bewust pending,
    zodat een webhook die tegen de verwachting in toch geld meldt niet stil
    genegeerd wordt. Hij mag daarna niets meer blokkeren, want anders kon de
    kassier na "Afbreken" geen contant of QR meer boeken.

    En een betaling zonder verwijzing bij de provider is een wees:
    ``PaymentService.create_payment`` en ``BtcpayService.create_invoice`` maken de
    ``Payment`` VOOR de call, dus een mislukte call laat er een achter zonder
    ``mollie_payment_id`` en zonder ``btcpay_invoice_id``. Daar kan nooit geld op
    binnenkomen (geen webhook verwijst ernaar) en niets ruimt hem op, dus zou hij
    de tafel permanent klemzetten. Zelfde gedachte als de clausule
    ``~Q(provider_creation_status="")`` in ``LIVE_PAYMENT_INTENT_Q``
    (payments/models.py), maar niet diezelfde Q: BTCPay vult dat veld niet, dus
    dan viel bitcoin buiten de grendel. Andersom telt een POS-intentie die al
    gereserveerd is maar nog geen ``mollie_payment_id`` heeft juist wél mee: daar
    kan de terminal al bezet zijn.
    """
    heeft_provider = (
        ~(Q(mollie_payment_id__isnull=True) | Q(mollie_payment_id=""))
        | ~(Q(btcpay_invoice_id__isnull=True) | Q(btcpay_invoice_id=""))
        # Een POS-intentie is al gereserveerd voordat Mollie een id teruggaf; die
        # leeft wel degelijk, want de terminal kan al bezet zijn.
        | ~Q(provider_creation_status="")
    )
    return order.payments.filter(heeft_provider, status="pending", pos_set_aside_at__isnull=True)


def _weg_van(payment: Payment) -> str:
    """Langs welke weg deze betaling loopt."""
    from payments.services_terminal import POS_METHOD

    if payment.btcpay_invoice_id:
        return BITCOIN
    if payment.method == POS_METHOD:
        return PIN
    return QR


def weiger_bij_andere_betaling(*, table: Table, order: Order, weg: str) -> None:
    """Een tafel betaalt met een ding tegelijk.

    Zonder deze grendel kan de kassier een QR starten, twijfelen, en er de
    terminal naast zetten. De server accepteert dan twee live betaalwegen op
    hetzelfde openstaande saldo, en de gast kan twee keer betalen voordat de
    eerste webhook binnen is. De knoppen in het scherm staan dan wel uit, maar
    dat is staat per tablet: een refresh of een tweede tablet omzeilt het.

    Een lopende betaling langs DEZELFDE weg is geen bezwaar; die wordt
    hergebruikt, zodat een dubbele tik dezelfde code oplevert.
    """
    for betaling in _levende_betalingen(order):
        andere = _weg_van(betaling)
        if andere != weg:
            raise TableError(
                gettext("Er loopt al een %(betaling)s op %(naam)s; breek die eerst af.")
                % {"betaling": _weg_naam(andere), "naam": table.naam}
            )


def lopende_betaling_naam(order: Order) -> str | None:
    """Hoe de betaling heet die nu op deze order loopt, of None."""
    betaling = _levende_betalingen(order).order_by("-created_at").first()
    return _weg_naam(_weg_van(betaling)) if betaling is not None else None


def _lopende_betaling(*, order: Order, weg: str) -> Payment | None:
    """Een nog openstaande betaling langs deze weg (dubbelklik geeft hetzelfde).

    Classificeren, niet filteren op veld: een pinbetaling draagt ook een
    mollie_payment_id, dus een veld-filter zou hem als "lopende QR" teruggeven
    en het scherm een lege code voorschotelen.
    """
    for betaling in _levende_betalingen(order).order_by("-created_at"):
        if _weg_van(betaling) == weg:
            return betaling
    return None


def start_qr_for_table(
    *,
    tenant: Tenant,
    actor: User,
    table_id: int,
    redirect_url: str,
    webhook_url: str,
    amount: Decimal | None = None,
) -> dict[str, Any]:
    """Start een Mollie-QR voor wat er nog op de tafel openstaat, of een deel (``amount``).

    Waarheids-contract: er ontstaat een pending betaling op het openstaande saldo,
    de order blijft ``not_paid`` en de tafel bezet. Pas de webhook rondt af en
    geeft de tafel vrij. Idempotent: een lopende QR wordt hergebruikt, zodat een
    dubbele tik dezelfde code oplevert.
    """
    from kassa.services.checkout import _qr_data_uri
    from payments.services import PaymentService

    table, order, openstaand = _te_betalen_order(tenant=tenant, table_id=table_id)
    weiger_bij_andere_betaling(table=table, order=order, weg=QR)
    bedrag = deelbedrag(openstaand, amount)

    bestaand = _lopende_betaling(order=order, weg=QR)
    if bestaand is not None:
        _weiger_ander_bedrag(table=table, lopend=bestaand, bedrag=bedrag, weg=QR)
        url = str((bestaand.metadata or {}).get("checkout_url", ""))
        return {
            "order_id": order.pk,
            "checkout_url": url,
            "qr": _qr_data_uri(url),
            "bedrag": str(bestaand.amount),
        }

    # Mollie-call buiten een transactie: geen DB-lock tijdens de HTTP-call.
    payment, checkout_url = PaymentService(tenant=tenant).create_payment(
        order=order, redirect_url=redirect_url, webhook_url=webhook_url, amount=bedrag
    )
    payment.metadata = {**(payment.metadata or {}), "checkout_url": checkout_url}
    payment.save(update_fields=["metadata", "updated_at"])

    log_activity(
        tenant=tenant,
        actor=actor,
        action="tafel_qr_gestart",
        target_type=_TARGET_TYPE,
        target_id=table.pk,
        target_label=f"{table.naam} ({order.order_number}, EUR {bedrag})",
    )
    return {
        "order_id": order.pk,
        "checkout_url": checkout_url,
        "qr": _qr_data_uri(checkout_url),
        "bedrag": str(bedrag),
    }


def start_bitcoin_for_table(
    *,
    tenant: Tenant,
    actor: User,
    table_id: int,
    redirect_url: str,
    amount: Decimal | None = None,
) -> dict[str, Any]:
    """Start een Lightning-betaling voor wat er openstaat, of een deel (``amount``).

    Spiegelbeeld van :pyfunc:`start_qr_for_table`, met dezelfde grendels en
    hetzelfde afrondpad; alleen de node verschilt.
    """
    from kassa.services.checkout import _qr_data_uri
    from orders.services.counter_bitcoin_payment import PAYMENT_LINK_KEY, RATE_KEY
    from payments.services_btcpay import BtcpayService

    table, order, openstaand = _te_betalen_order(tenant=tenant, table_id=table_id)
    weiger_bij_andere_betaling(table=table, order=order, weg=BITCOIN)
    bedrag = deelbedrag(openstaand, amount)

    bestaand = _lopende_betaling(order=order, weg=BITCOIN)
    if bestaand is not None:
        _weiger_ander_bedrag(table=table, lopend=bestaand, bedrag=bedrag, weg=BITCOIN)
        link = str((bestaand.metadata or {}).get(PAYMENT_LINK_KEY, ""))
        return {
            "order_id": order.pk,
            "link": link,
            "qr": _qr_data_uri(link),
            "bedrag": str(bestaand.amount),
        }

    service = BtcpayService(tenant)
    payment, _checkout_url = service.create_invoice(order, redirect_url=redirect_url, amount=bedrag)
    payment_link, rate = service.lightning_payment_details(str(payment.btcpay_invoice_id))
    extra: dict[str, Any] = {PAYMENT_LINK_KEY: payment_link}
    if rate is not None:
        extra[RATE_KEY] = str(rate)
    payment.metadata = {**(payment.metadata or {}), **extra}
    payment.save(update_fields=["metadata", "updated_at"])

    log_activity(
        tenant=tenant,
        actor=actor,
        action="tafel_bitcoin_gestart",
        target_type=_TARGET_TYPE,
        target_id=table.pk,
        target_label=f"{table.naam} ({order.order_number}, EUR {bedrag})",
    )
    return {
        "order_id": order.pk,
        "link": payment_link,
        "qr": _qr_data_uri(payment_link),
        "bedrag": str(bedrag),
    }


def cancel_qr_for_table(*, tenant: Tenant, actor: User, table_id: int) -> None:
    """Breek een lopende tafel-QR af. De tafel blijft gewoon bezet."""
    _annuleer(
        tenant=tenant,
        actor=actor,
        table_id=table_id,
        weg=QR,
        actie="tafel_qr_afgebroken",
        woord="online",
    )


def cancel_bitcoin_for_table(*, tenant: Tenant, actor: User, table_id: int) -> None:
    """Breek een lopende Lightning-betaling af. De tafel blijft gewoon bezet."""
    _annuleer(
        tenant=tenant,
        actor=actor,
        table_id=table_id,
        weg=BITCOIN,
        actie="tafel_bitcoin_afgebroken",
        woord="Bitcoin-betaling",
    )


def cancel_pin_for_table(*, tenant: Tenant, actor: User, table_id: int) -> None:
    """Breek een lopende pin aan tafel af ZONDER de rekening te annuleren.

    Bewust anders dan ``cancel_pin_sale``, dat een losse toonbankverkoop op
    ``cancelled`` zet: aan een tafel IS de order de rekening. Die annuleren
    betekent dat alles wat het gezelschap gegeten heeft uit de omzet valt en dat
    de tafel achterblijft met een bestelling die niet meer af te rekenen is,
    precies op het moment dat de kassier op Afbreken drukt omdat de terminal
    hapert. Het afhaal-pad werkt daar al omheen (``cancel_pin_for_pickup``).

    De betaling blijft ``pending`` en gaat opzij (``set_aside_pin_payment``): een
    POS-opdracht is bij Mollie niet in te trekken, en een eindstatus zou een
    alsnog binnenkomend bedrag stil laten negeren. Opzij gezet blokkeert hij geen
    volgende betaalweg meer, dus contant of QR kan daarna gewoon.

    Weigert als het geld al binnen is: dan moet de tafel juist afgerekend worden.
    """
    from kassa.services.pin_sale import (
        PinSaleError,
        _stop_pos_payment_at_mollie,
        set_aside_pin_payment,
    )
    from payments.models import HAS_PROVIDER_REFERENCE_Q, PinAttemptEvent
    from payments.pin_attempt_log import SOURCE_STOP, record_pin_event
    from payments.services_terminal import POS_METHOD
    from payments.terminal_providers import reference_of

    table = _lock_table_lezend(tenant=tenant, table_id=table_id)
    order = table.current_order
    if order is None:
        raise TableError(
            gettext("%(naam)s is vrij; er valt niets af te breken.") % {"naam": table.naam}
        )
    if order.amount_paid > 0 and order.outstanding_balance <= 0:
        raise TableError(
            gettext("Er is al betaald aan %(naam)s; reken de tafel af in plaats van af te breken.")
            % {"naam": table.naam}
        )

    # Eerst bij Mollie kijken of de kaart al belast is. Anders kan de kassier
    # afbreken, contant aannemen, en komt de betaling daarna alsnog binnen op een
    # tafel die net is afgesloten: dubbel geld, met alleen een alert achteraf.
    # Het afhaal-pad slaat deze lezing over omdat de order daar blijft staan; een
    # tafel wordt na het afbreken juist meestal afgerekend.
    #
    # Best-effort: is Mollie of het netwerk onbereikbaar, dan zetten we de poging
    # gewoon opzij. Een kassier met een hangende terminal moet altijd verder
    # kunnen; alleen een expliciet "al betaald" houdt hem tegen.
    lopend = (
        order.payments.filter(HAS_PROVIDER_REFERENCE_Q, method=POS_METHOD, status="pending")
        .order_by("-created_at")
        .first()
    )
    if lopend is not None and (reference := reference_of(lopend)):
        try:
            _stop_pos_payment_at_mollie(tenant, lopend, reference)
        except PinSaleError as exc:
            raise TableError(str(exc)) from exc
        except Exception:
            logger.warning(
                "tafel_pin_afbreken_zonder_mollie_check",
                table_id=table.pk,
                order_id=order.pk,
            )
            # In het logboek moet te zien zijn dat er NIET gelezen kon worden: anders is
            # dit bij een geschil niet te onderscheiden van "de aanbieder zei open".
            record_pin_event(
                lopend,
                kind=PinAttemptEvent.KIND_STOP_REFUSED,
                source=SOURCE_STOP,
                detail={"reason": "provider_unreachable"},
            )

    try:
        set_aside_pin_payment(tenant=tenant, order_id=order.pk)
    except PinSaleError as exc:
        raise TableError(str(exc)) from exc

    log_activity(
        tenant=tenant,
        actor=actor,
        action="tafel_pin_afgebroken",
        target_type=_TARGET_TYPE,
        target_label=f"{table.naam} ({order.order_number})",
        target_id=table.pk,
    )


def _annuleer(
    *, tenant: Tenant, actor: User, table_id: int, weg: str, actie: str, woord: str
) -> None:
    """De gedeelde afbreek-route.

    Geld-leidend, net als bij afhaal: is er al iets binnen, dan mag afbreken niet,
    want dan moet de tafel juist afgerekend worden. De order wordt niet
    geannuleerd (het is een lopende tafel) en de tafel blijft bezet; alleen de
    openstaande betaling gaat op ``cancelled`` zodat een late webhook niets meer
    kan doen.

    Let op de spelling: Mollie schrijft ``canceled`` met een l, ons model
    ``cancelled`` met twee (``Payment.STATUS_CHOICES``, en de mapping in
    ``payments/services.py``). Met de Mollie-spelling staat de status buiten
    ``terminal_statuses`` van de webhook en loopt een late betaling gewoon door:
    de tafel sluit dan alsnog terwijl de kassier hem net contant afrekende.
    """
    from orders.models import Order

    table = _lock_table_lezend(tenant=tenant, table_id=table_id)
    order = table.current_order
    if order is None:
        raise TableError(
            gettext("%(naam)s is vrij; er valt niets af te breken.") % {"naam": table.naam}
        )

    with transaction.atomic():
        # tenant-unscoped: de order van deze tenant-gescoopte tafel
        locked: Order = Order.objects.select_for_update().get(pk=order.pk)
        if locked.amount_paid > 0 and locked.outstanding_balance <= 0:
            raise TableError(
                gettext(
                    "Er is al betaald aan %(naam)s; reken de tafel af in plaats van af te breken."
                )
                % {"naam": table.naam}
            )
        lopend = _lopende_betaling(order=locked, weg=weg)
        if lopend is not None:
            lopend.status = "cancelled"
            lopend.save(update_fields=["status", "updated_at"])

    log_activity(
        tenant=tenant,
        actor=actor,
        action=actie,
        target_type=_TARGET_TYPE,
        target_id=table.pk,
        target_label=f"{table.naam} ({order.order_number}, {woord})",
    )
