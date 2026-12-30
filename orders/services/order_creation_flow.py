"""Order-creation flow: één pad voor alle payment-methods.

Achtergrond: vóór mei 2026 zaten cod/on_account/not_paid-orders bij creatie
direct op ``status='processing'``, waardoor de ``pending -> processing``
transitie nooit liep en bevestigings-/bakker-mails uitbleven. Mollie liep
wel via die transitie (via webhook) en stuurde dus wel mail.

Deze module geeft één entrypoint dat na ``Order.objects.create()`` voor
niet-Mollie payment-methods een synthetische transitie doet, zodat het
bestaande side-effect-pad in :pyfunc:`OrderStatusService.transition`
consistent draait. Voor Mollie blijft de webhook verantwoordelijk.

Skip-helpers houden de side-effect-flow domein-bewust:

- ``should_send_processing_emails`` skipt ALLE mails voor recurring-orders
  (die hebben een eigen mail-pad via ``auto_recurring_order_created.html``).
- ``should_send_baker_email`` skipt alleen de bakker-mail voor staff-
  aangemaakte orders (de bakker maakte de order zelf en hoeft geen self-
  notification).

Skip-checks horen hier als fail-closed vangnet (ADR-0002 regel 2) zodat
callsites die de buitendeur omzeilen (management commands, shell, tests)
dezelfde regels respecteren.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import transaction

from core.logging import get_logger
from core.models.audit_log import ActorType
from orders.models import OrderCreatedVia

if TYPE_CHECKING:
    from orders.models import Order

logger = get_logger(__name__)


# Payment-methods waarvoor we direct na creatie naar processing transitioneren.
# Mollie ontbreekt bewust: die wacht op de webhook-bevestiging van Mollie.
_DIRECT_TRANSITION_METHODS = frozenset({"cod", "on_account", "not_paid"})


def _should_direct_transition(order: Order, payment_method: str) -> bool:
    """Mag deze order direct pending -> processing?

    De frozenset blijft de basis (nooit globaal gewijzigd). De tenant-instelling
    ``require_payment_before_processing`` haalt alléén ``not_paid`` uit de directe
    transitie (blijft pending tot betaald). ``cod`` (afrekenen bij afhalen) en
    ``on_account`` (loopt via factuur) blijven altijd direct; ``mollie`` zit sowieso
    niet in de set (wacht op de webhook).
    """
    if payment_method not in _DIRECT_TRANSITION_METHODS:
        return False
    if payment_method == "not_paid" and order.tenant.require_payment_before_processing:
        return False
    return True


def finalize_order_status(
    order: Order, payment_method: str, *, notify_customer: bool = True
) -> None:
    """Orkestreer ``pending -> processing`` voor niet-Mollie orders.

    Wordt aangeroepen vanuit :pyfunc:`orders.services.order_create.create_order`
    direct na de ``Order.objects.create(..., status='pending')``. Voor Mollie
    is dit een no-op (de Mollie-webhook handelt de transitie later af).

    De transitie krijgt ``via='system'`` zodat ``OrderStatusLog`` deze
    synthetische stap onderscheidt van handmatige bakker-transities
    (``via='backoffice'``) en Mollie-webhook-transities (``via='webhook'``).

    ``notify_customer=False`` geeft de wens van de balie door om deze bestelling
    stil in te voeren: de transitie loopt, maar de bevestigingsmails op die tak
    blijven achterwege. Default True = bestaand gedrag.
    """
    if not _should_direct_transition(order, payment_method):
        return

    from orders.services.order_status import OrderStatusService

    OrderStatusService().transition(
        order,
        "processing",
        reason=f"Direct-create voor {payment_method}",
        via="system",
        notify_customer=notify_customer,
    )


def settle_zero_amount_order(order: Order) -> None:
    """Handel een EUR 0-order af zonder betaalstap: ``pending -> processing``.

    Bedoeld voor orders met een totaal van EUR 0 (bijv. een 100%-kortings-
    klant). Voor die orders bestaat geen betaalbare Mollie-betaling; zonder deze
    settle bleven ze op ``pending`` staan (de webhook vuurt nooit) en werden ze
    uiteindelijk door ``cancel_expired_orders`` geannuleerd (de EUR 0-limbo).

    Wat het WEL doet:
    - Transitioneert de order via :pymeth:`OrderStatusService.transition` naar
      ``processing`` met ``via="system"``, zodat de bestaande side-effects
      meelopen (bevestigingsmail via ``_send_processing_emails`` met atomic
      guard, bakker-notificatie, auto-factuur). Geen mail-duplicatie.
    - Is idempotent: no-op als de order niet (meer) op ``pending`` staat, dus
      een dubbele checkout-submit of retry forceert geen tweede transitie.

    Wat het NIET doet:
    - Geen Payment-record aanmaken (``Payment.amount`` heeft
      ``MinValueValidator(0.01)``; een EUR 0-payment botst met dat contract).
    - De EUR 0-voorwaarde niet zelf her-valideren: de transitie-guard
      ``_guard_pending_to_processing`` is de single source of truth en geeft
      alleen ``total <= 0`` vrij. Een caller die deze helper op een EUR > 0-order
      zonder betaling loslaat, faalt fail-closed met ``InvalidTransitionError``.
    """
    if order.status != "pending":
        return

    from orders.services.order_status import OrderStatusService

    OrderStatusService().transition(
        order,
        "processing",
        reason="Geen betaling nodig (EUR 0)",
        via="system",
    )


def should_send_processing_emails(order: Order) -> bool:
    """Return False voor recurring-, counter- en digital-orders, True anders.

    Geldt voor zowel klant-mail als bakker-mail in één keer. Recurring heeft
    eigen mail-pad (auto_recurring_order_created.html). Counter-orders zijn
    toonbankverkoop met de klant fysiek aanwezig - geen bevestigingsmail nodig.

    Split-children van een recurring-parent skippen ook: de klant kreeg bij
    de oorspronkelijke recurring-aanmaak al een mail, een tweede confirmatie
    per child is dubbel.
    """
    if order.created_via in (OrderCreatedVia.RECURRING_CRON, OrderCreatedVia.INTERN):
        # intern: de bakker bestelt voor zijn eigen verkooppunt, er is geen klant.
        return False
    if order.fulfilment_type in ("counter", "digital"):
        # digital: de klant krijgt per recept een eigen mail, geen bevestiging erbij.
        return False
    parent = order.split_parent
    if parent is not None and parent.created_via == OrderCreatedVia.RECURRING_CRON:
        return False
    return True


def is_kassabon(order: Order) -> bool:
    """True voor een toonbankverkoop die in de kassa is gemaakt.

    De klant staat dan aan de balie: een afgebroken of mislukte betaling rekent de
    kassa direct anders af. Zo'n bon krijgt daarom geen "geannuleerd"- of
    "betaling mislukt"-mail; die laatste bevat een betaallink en kan anders tot
    dubbel betalen leiden. Belangrijk sinds een losse bon op een echte klant staat
    (docs/features/kassa-upsell-gefactureerd.md). Counter-orders via de webshop of
    de Mollie-testbetaling vallen hier niet onder.
    """
    return order.fulfilment_type == "counter" and order.created_via == OrderCreatedVia.KASSA


def should_send_baker_email(order: Order) -> bool:
    """Return False voor staff-aangemaakte en interne orders, True anders.

    De bakker maakt staff-orders zelf aan en heeft geen self-notification
    nodig. Klant-mail wordt wel verstuurd (de klant moet de bevestiging
    krijgen ook al heeft de bakker hem ingeklopt).
    """
    return order.created_via not in (OrderCreatedVia.STAFF_BACKOFFICE, OrderCreatedVia.INTERN)


def finalize_split_child_status(child: Order) -> dict[str, str]:
    """Zet split-child via ``pending -> processing`` zodat de klant-mail loopt.

    Roept :pymeth:`OrderStatusService.transition` aan met
    ``skip_auto_invoice=True``: het bestaande side-effect-pad verstuurt de
    bevestigingsmail, maar er wordt geen factuur per child aangemaakt
    (factuur-logica blijft bij de parent of via verzamelfactuur).

    Counter-orders en split-children van een recurring-parent skippen de
    mail (zie :pyfunc:`should_send_processing_emails`); we markeren dat
    expliciet in het return-resultaat zodat ``SplitOperationLog`` per child
    kan loggen waarom geen mail is gegaan.

    Returns:
        Dict met één key ``status`` (``"sent"`` / ``"failed"`` /
        ``"skipped_recurring"`` / ``"skipped_counter"``).
    """
    if child.fulfilment_type == "counter":
        mail_status = "skipped_counter"
    else:
        parent = child.split_parent
        if parent is not None and parent.created_via == OrderCreatedVia.RECURRING_CRON:
            mail_status = "skipped_recurring"
        else:
            mail_status = "sent"

    from orders.services.order_status import OrderStatusService

    try:
        OrderStatusService().transition(
            child,
            "processing",
            via="system",
            reason="Split-child auto-finalize",
            skip_auto_invoice=True,
        )
    except Exception:
        logger.exception("split_child_finalize_failed", order_number=child.order_number)
        return {"status": "failed"}

    return {"status": mail_status}


def _wacht_op_restbedrag(order: Order) -> bool:
    """Is er wel betaald, maar nog niet alles? Dan mag de verkoop niet dicht.

    Leest vers en met de order op slot: komen twee deelbetalingen tegelijk binnen,
    dan wacht de tweede op de eerste en ziet hij beide bedragen. Zonder dat slot
    zien ze allebei alleen hun eigen deel en sluit niemand de rekening.

    Zonder enige betaalde betaling geldt de regel niet: zo'n verkoop (EUR 0) heeft
    geen betaling om op te wachten.
    """
    from orders.models import Order as OrderModel

    # Geen savepoint: binnen de webhook hoort dit slot te blijven staan tot diens commit.
    with transaction.atomic(savepoint=False):
        # tenant-unscoped: dezelfde order die de aanroeper al heeft
        vers = OrderModel.objects.select_for_update().prefetch_related("payments").get(pk=order.pk)
        betaald, open_saldo = vers.amount_paid, vers.outstanding_balance
    if betaald <= 0 or open_saldo <= 0:
        return False
    logger.info(
        "counter_finalize_waits_for_balance",
        order_number=order.order_number,
        outstanding=str(open_saldo),
    )
    return True


def finalize_counter_order_after_payment(order: Order) -> None:
    """Rond een counter-order af nadat de betaling extern is bevestigd.

    Aangeroepen vanuit de Mollie-webhook (``payments.services.process_webhook``)
    nadat een QR-betaling aan de toonbank op ``paid`` staat en de order naar
    ``processing`` is getransitioneerd. Toonbankverkoop is dan direct klaar:
    ``processing -> completed`` + de bon naar ``order.receipt_email`` (indien
    gezet). Webhook-gedreven zodat het ook werkt als de kassa-tablet intussen
    is weggeklikt.

    No-op voor niet-counter orders en als de order niet (meer) op ``processing``
    staat (idempotent / fail-safe; een herhaalde webhook doet niets dubbels).
    Ook een no-op zolang er na een deelbetaling nog iets openstaat: de verkoop of
    tafel blijft dan staan tot de betaling die het saldo op nul brengt.
    De bon-verzending mag de webhook nooit breken.
    """
    if order.fulfilment_type != "counter" or order.status != "processing":
        return
    if _wacht_op_restbedrag(order):
        return

    from orders.services.order_status import InvalidTransitionError, OrderStatusService

    try:
        OrderStatusService().transition(
            order, "completed", via="webhook", reason="Kassa QR-betaling bevestigd"
        )
    except InvalidTransitionError:
        logger.warning("counter_finalize_transition_failed", order_number=order.order_number)
        return

    # Hing deze bestelling aan een tafel, dan is die nu vrij: het geld is binnen
    # en de order is afgerond. Fail-safe: een fout hier mag de webhook nooit
    # terugdraaien, net als de bon en de audit hieronder.
    try:
        from kassa.services.tafelplan import finish_table_after_payment

        finish_table_after_payment(order)
    except Exception:  # noqa: BLE001
        logger.warning("tafel_vrijgeven_na_betaling_mislukt", order_number=order.order_number)

    # Observability: een via-QR afgeronde toonbankverkoop verschijnt nu net als
    # een contant/pin-verkoop in het support-snapshot (build_support_snapshot
    # leest AuditLog). Webhook-gedreven, dus actor = systeem. Een audit-fout mag
    # de webhook nooit terugdraaien (zelfde posture als de bon hieronder).
    try:
        from orders.services.audit import log_kassa_sale

        log_kassa_sale(
            order,
            total=order.total,
            payment_method=order.payment_method,
            actor_type=ActorType.SYSTEM,
        )
    except Exception:
        logger.exception("counter_finalize_audit_failed", order_number=order.order_number)

    if order.receipt_email:
        from orders.services.receipt import enqueue_receipt

        try:
            enqueue_receipt(order, order.receipt_email)
        except Exception:
            logger.exception("counter_receipt_send_failed", order_number=order.order_number)

    # Bonprinters (ADR-0024): bonnen en klantbon na een betaling via QR of terminal. Faalt nooit
    # door naar de webhook; zonder toestel gelden de printroutes van de zaak.
    from kassa.services.kassaprint import na_afrekenen

    na_afrekenen(tenant=order.tenant, order=order, contant=False)


def _is_settled_pos_pickup(order: Order) -> bool:
    """True als ``order`` een afhaal-order is die volledig via de pinterminal is voldaan.

    Het vangnet-signaal om ongeacht de marker af te ronden: een ``paid``
    ``pointofsale``-Payment die de order volledig dekt (``outstanding_balance <= 0``)
    betekent intrinsiek dat de klant NU aan de balie staat (de terminal staat fysiek
    aan de toonbank). Strikt op ``pointofsale`` + ``fulfilment=pickup`` gekeyd, zodat
    online-vooruitbetaalde afhaal (mollie/QR) en toonbankverkoop (``counter``) NIET
    als POS-afhaal lezen.
    """
    from payments.services_terminal import POS_METHOD

    if order.fulfilment_type != "pickup":
        return False
    if order.outstanding_balance > 0:
        return False
    return order.payments.filter(method=POS_METHOD, status="paid").exists()


def finalize_kassa_pickup_after_payment(order: Order) -> bool:
    """Rond een afhaal-order af nadat een kassa-betaling is bevestigd.

    Aangeroepen vanuit de Mollie-webhook (``payments.services.process_webhook``)
    voor afhaal-orders die aan de kassa worden afgerekend. De klant staat aan de
    balie en betaalt nu, dus de order gaat direct naar ``completed`` (afgehaald).
    Werkt vanuit zowel ``ready_pickup`` als ``processing`` (beide -> completed in de
    matrix), zodat de generieke processing-transitie van de webhook hier wordt
    overgeslagen en een order niet onnodig terug naar ``processing`` valt.

    Rondt af als de order een kassa-afhaal is die nu betaald is, langs twee sporen:
    - de marker ``kassa_settle_on_payment`` staat (kassa-QR/pin flagde 'm vooraf), OF
    - vangnet: de order is volledig via de pinterminal (``pointofsale``) voldaan
      (:func:`_is_settled_pos_pickup`). Zo valt een POS-betaalde afhaal nooit terug
      naar ``processing`` als de marker om wat voor reden ook False staat
      (order 2026-0748), terwijl online-vooruitbetaalde afhaal en counter-verkoop
      buiten schot blijven.

    Retourneert ``True`` als de order is afgerond, ``False`` als dit geen (af te
    ronden) kassa-afhaal is - dan handelt de webhook de order generiek af. No-op
    (``False``) als de status al voorbij is (idempotent / fail-safe bij een herhaalde
    webhook). De marker wordt na de transitie gewist; de bon naar
    ``order.receipt_email`` (indien gezet) mag de webhook nooit breken.

    Draait binnen de webhook-transactie en herleest de order ONDER lock
    (``select_for_update``): zo is de marker-waarde gezaghebbend, ook als
    ``cancel_qr_for_pickup`` de marker gelijktijdig net heeft gewist. Zonder die
    herlezing zou een stale ``True`` de order alsnog afronden tegen de annulering
    in. Vereist dus een actieve transactie (gegarandeerd door de webhook).
    """
    from orders.models import Order as OrderModel

    locked: Order = OrderModel.objects.select_for_update().get(pk=order.pk)
    if locked.status not in ("ready_pickup", "processing"):
        return False
    if not (locked.kassa_settle_on_payment or _is_settled_pos_pickup(locked)):
        return False
    if locked.amount_paid > 0 and locked.outstanding_balance > 0:
        # Een deel betaald (splitsen): de bestelling blijft klaarstaan met de rest.
        from orders.services.kassa_settle_marker import set_kassa_settle_marker

        set_kassa_settle_marker(
            locked, False, via="webhook_kassa_pickup_deel", reason="Deel betaald, rest staat open"
        )
        return True

    from orders.services.order_status import InvalidTransitionError, OrderStatusService

    try:
        OrderStatusService().transition(
            locked, "completed", via="webhook", reason="Kassa afhaal-betaling bevestigd"
        )
    except InvalidTransitionError:
        logger.warning("kassa_pickup_finalize_transition_failed", order_number=locked.order_number)
        return False

    from orders.services.kassa_settle_marker import set_kassa_settle_marker

    set_kassa_settle_marker(
        locked,
        False,
        via="webhook_kassa_pickup_finalize",
        reason="Afhaal-order afgerond na kassa-betaling",
    )

    if locked.receipt_email:
        from orders.services.receipt import enqueue_receipt

        try:
            enqueue_receipt(locked, locked.receipt_email)
        except Exception:
            logger.exception("kassa_pickup_receipt_send_failed", order_number=locked.order_number)

    if locked.tenant.gift_vouchers_enabled:
        # Een cadeaubon in de afhaalbestelling: de klant staat aan de balie (zelfde print als
        # na contant afrekenen in ``pickup_settle``). Na de commit; printen breekt nooit iets.
        from django.db import transaction

        from kassa.services.kassaprint import cadeaubonnen_na_afhalen

        transaction.on_commit(lambda: cadeaubonnen_na_afhalen(tenant=locked.tenant, order=locked))

    return True
