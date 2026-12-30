"""
Order status transition service with guards and side-effects.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.constants import (
    ORDER_STATUS_CANCELLED,
    ORDER_STATUS_COMPLETED,
    ORDER_STATUS_FAILED,
    ORDER_STATUS_PENDING,
    ORDER_STATUS_PROCESSING,
    ORDER_STATUS_READY_PICKUP,
    ORDER_STATUS_READY_SHIPPING,
    ORDER_STATUS_REFUNDED,
)
from core.logging import get_logger

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from orders.models import Order, OrderStatusLog

logger = get_logger(__name__)


# Transition matrix: status -> list of valid next statuses
TRANSITIONS: dict[str, list[str]] = {
    ORDER_STATUS_PENDING: [ORDER_STATUS_PROCESSING, ORDER_STATUS_CANCELLED, ORDER_STATUS_FAILED],
    ORDER_STATUS_PROCESSING: [
        ORDER_STATUS_READY_PICKUP,
        ORDER_STATUS_READY_SHIPPING,
        ORDER_STATUS_COMPLETED,
        ORDER_STATUS_CANCELLED,
        ORDER_STATUS_REFUNDED,
    ],
    ORDER_STATUS_READY_PICKUP: [
        ORDER_STATUS_PROCESSING,
        ORDER_STATUS_COMPLETED,
        ORDER_STATUS_CANCELLED,
    ],
    ORDER_STATUS_READY_SHIPPING: [
        ORDER_STATUS_PROCESSING,
        ORDER_STATUS_COMPLETED,
        ORDER_STATUS_CANCELLED,
    ],
    ORDER_STATUS_COMPLETED: [ORDER_STATUS_REFUNDED],
    # failed -> processing: de klant betaalt alsnog nadat de eerste poging verliep.
    # Zonder deze overgang bleef het geld binnen terwijl de bestelling dood bleef
    # (prod: order 2026-0478, EUR 12,00 iDEAL op een order met status failed). De
    # guard eist een betaalde betaling, dus activeren zonder geld kan niet.
    ORDER_STATUS_FAILED: [ORDER_STATUS_PENDING, ORDER_STATUS_PROCESSING],
}

# Overgangen die een bestelling activeren: dezelfde guard en dezelfde
# bevestigings-side-effects, of de klant nu meteen of pas bij de tweede poging betaalt.
ACTIVATING_FROM: tuple[str, ...] = (ORDER_STATUS_PENDING, ORDER_STATUS_FAILED)


def _zelf_verzonden_toegestaan(order: Order, via: str) -> bool:
    """Zonder actieve koppeling mag de bakker een post-bestelling zelf op onderweg zetten."""
    if via != "handmatig":
        return False
    from integrations.services.vervoerder_koppeling import actieve_koppeling

    return actieve_koppeling(order.tenant) is None


class InvalidTransitionError(ValueError):
    """Raised when an invalid status transition is attempted."""

    pass


class OrderStatusService:
    """Service for managing order status transitions with guards and side-effects."""

    def transition(
        self,
        order: Order,
        new_status: str,
        actor: User | None = None,
        reason: str = "",
        via: str = "backoffice",
        skip_auto_invoice: bool = False,
        notify_customer: bool = True,
    ) -> Order:
        """Transition an order to a new status.

        ``skip_auto_invoice=True`` overslaat ``_auto_create_invoice`` op de
        pending->processing tak. Gebruikt door de split-child-finalize flow
        (mail wel, factuur niet; verzamelfactuur blijft op parent-niveau).
        Default False = backward-compatible.

        ``notify_customer=False`` onderdrukt de automatische klant-mail op twee
        takken, en alleen de mail:

        - ``* -> cancelled``: geen annuleringsmail (de dagomzet-correctie blijft
          wel lopen). Gebruikt door de systeem-annulering bij het pauzeren van
          een herhaalafspraak: venster-orders worden geannuleerd zonder
          per-order klant-mail, de klant krijgt een enkele pauze-bevestiging.
        - ``pending/failed -> processing``: geen bevestigingsmail. Gebruikt door
          de balie die een bestelling administratief invoert (een levering die
          al geweest is). De auto-factuur en de omzet-inhaalslag op die tak
          lopen ongewijzigd door, zodat de bestelling wel factureerbaar blijft.
          Let op: dit onderdrukt het hele mail-blok van die tak, dus ook de
          bakker-notificatie (die bij staff-orders sowieso al wegvalt).

        Default True = huidig gedrag.

        Raises:
            InvalidTransitionError: If the transition is not allowed
        """
        from orders.models import OrderStatusLog

        old_status = order.status

        # Validate transition
        allowed = TRANSITIONS.get(old_status, [])
        if new_status not in allowed:
            raise InvalidTransitionError(
                f"Cannot transition from '{old_status}' to '{new_status}'. Allowed: {allowed}"
            )
        if new_status == ORDER_STATUS_READY_PICKUP and order.shipping_method:
            # Post wordt nooit afgehaald: de afhaalmail zou de klant op het verkeerde been zetten.
            raise InvalidTransitionError(
                "Een bestelling per post kan niet op Klaar voor afhaal. Meld hem als ingepakt."
            )
        if (
            new_status == ORDER_STATUS_READY_SHIPPING
            and order.shipping_method
            and via != "webhook"
            and not _zelf_verzonden_toegestaan(order, via)
        ):
            # Post: "onderweg" komt van de eerste scan van de vervoerder; zonder koppeling
            # alleen via "Verzonden" (orders/services/verzonden.py). Zie verzendkoppeling.md.
            raise InvalidTransitionError(
                "Een bestelling per post gaat pas op onderweg als PostNL het pakket scant. "
                "Meld hem als ingepakt."
            )
        if new_status in (ORDER_STATUS_READY_SHIPPING, ORDER_STATUS_COMPLETED) and via != "webhook":
            # Herroeping vóór verzending: niet versturen en niet voltooien tot de bakker hem
            # verwerkt (docs/features/herroeping.md, Blokkade). Een scan van de vervoerder
            # (webhook) is de werkelijkheid en gaat wel door.
            from orders.services.herroeping import herroeping_weigerreden

            reden = herroeping_weigerreden(order) if order.shipping_method else None
            if reden:
                raise InvalidTransitionError(reden)

        if new_status == ORDER_STATUS_COMPLETED and via != "webhook":
            # Niet betaald, geen factuur, geen reden: eerst kiezen hoe hij is afgerekend,
            # anders belandt hij nergens in de boekhouding. Een webhook (betaling of
            # vervoerder) is de werkelijkheid en gaat door; de nachtelijke controle
            # meldt wat dan overblijft. Zie orders/services/order_settlement.py.
            from orders.services.order_settlement import needs_settlement

            if needs_settlement(order):
                raise InvalidTransitionError(
                    "Kies eerst hoe deze bestelling is afgerekend: betaald, op rekening "
                    "of geen omzet."
                )

        # Execute guards
        self._check_guards(order, old_status, new_status)

        self._refuse_used_sold_voucher(order, new_status)

        # Update order. completed_at legt het geld-binnen-moment vast (balie-betalingen):
        # alleen zetten bij de overgang naar 'voltooid', nooit wissen (ook niet bij refund).
        order.status = new_status
        update_fields = ["status", "updated_at"]
        if new_status == ORDER_STATUS_COMPLETED:
            from django.utils import timezone

            order.completed_at = timezone.now()
            update_fields.append("completed_at")
        order.save(update_fields=update_fields)

        # Create audit log
        OrderStatusLog.objects.create(
            order=order,
            old_status=old_status,
            new_status=new_status,
            actor=actor,
            via=via,
            reason=reason,
        )

        self._settle_gift_vouchers(order, new_status, actor)

        # Trigger side-effects
        self._trigger_side_effects(
            order, old_status, new_status, skip_auto_invoice, notify_customer
        )

        return order

    @staticmethod
    def _refuse_used_sold_voucher(order: Order, new_status: str) -> None:
        """Een verkochte cadeaubon waar al iets van uitgegeven is, kan niet meer terug."""
        if new_status not in ("cancelled", ORDER_STATUS_REFUNDED):
            return
        if not order.tenant.gift_vouchers_in_use:
            return
        from django.utils.translation import gettext

        from vouchers.services.restore import SOLD_VOUCHER_USED, sold_voucher_used

        if sold_voucher_used(order):
            raise InvalidTransitionError(gettext(SOLD_VOUCHER_USED))

    @staticmethod
    def _settle_gift_vouchers(order: Order, new_status: str, actor: User | None) -> None:
        """Cadeaubonnen bij een statuswissel (docs/features/kassa-cadeaubon.md).

        Naar verwerkt of voltooid: een betaalde bonregel wordt een bon met saldo (kassa, tafel
        en webshop). Naar geannuleerd of terugbetaald: wat met een bon betaald was gaat terug op
        de bon, en een verkochte bon vervalt. Dat laatste ook als cadeaubonnen intussen uit
        staan (``gift_vouchers_in_use``).

        Bewust niet bij "mislukt": een open rekening kan na een mislukte pin gewoon verder
        betaald worden en het bondeel telt dan nog mee. Terugzetten gebeurt pas als de verkoop
        vervalt (annuleren, of "klant maakt het niet af" op de balierekening).
        """
        if not order.tenant.gift_vouchers_in_use:
            return
        if new_status in ("processing", ORDER_STATUS_COMPLETED):
            if not order.tenant.gift_vouchers_enabled:
                return
            from vouchers.services.issuance import issue_vouchers_for_order
            from vouchers.services.mail import mail_vouchers

            if issue_vouchers_for_order(order):
                mail_vouchers(order)
            return
        if new_status in ("cancelled", ORDER_STATUS_REFUNDED):
            from vouchers.services.restore import restore_vouchers_for_order, void_sold_vouchers

            restore_vouchers_for_order(order, actor)
            void_sold_vouchers(order, actor)

    def _check_guards(self, order: Order, old_status: str, new_status: str) -> None:
        """
        Check guard conditions for a transition.

        Raises:
            InvalidTransitionError: If a guard fails
        """
        # Guard: activering (pending/failed -> processing) vereist betaling OF cod/on_account
        if old_status in ACTIVATING_FROM and new_status == "processing":
            self._guard_pending_to_processing(order)

        # Guard: * -> cancelled not allowed if locked ProductionBatch exists
        if new_status == "cancelled":
            self._guard_cancelled_no_locked_batch(order)

    def _guard_pending_to_processing(self, order: Order) -> None:
        """
        Guard for activering (pending/failed -> processing).

        Allows if:
        - Order is a paid_via_split_parent child (al afgerekend via de moeder-
          order; geen eigen Payment-record, anders blokkeert een geerfde
          mollie/contant/pin-methode de finalize-loop van de split).
        - Payment method is cod, on_account, or not_paid (geen Payment-record
          verwacht; de bakker int de betaling buiten Mollie om).
        - Order-totaal is EUR 0 (of minder): geen betaling nodig, mag altijd
          door (bijv. een 100%-kortingsklant). Voorkomt de EUR 0-limbo waarin
          een Mollie-order zonder betaalbare betaling op ``pending`` bleef staan.
        - OR order has a paid order payment (Mollie-flow); a paid modification
          payment (bijbetaling op een wijziging) does not count.
        """
        if order.total is not None and order.total <= 0:
            return

        if order.paid_via_split_parent or order.payment_method in (
            "cod",
            "on_account",
            "not_paid",
        ):
            return

        # Alleen een betaalde *bestellingsbetaling* activeert. Een bijbetaling op
        # een orderwijziging (Payment.purpose="modification") telt nooit: die zette
        # anders na een verlopen of dubbele wijziging een onbetaalde bestelling in
        # productie (BakteamROOD okt 2026, BTR-2026-0001). Bewust geen som-regel:
        # "verschil contant bij ophalen" (wijziging onder de online-grens) laat een
        # betaalde bestelling met een hoger totaal achter, en die moet gewoon door.
        from payments.models import Payment

        has_paid = (
            order.payments.filter(status="paid")
            .exclude(purpose=Payment.PURPOSE_MODIFICATION)
            .exists()
        )
        if not has_paid:
            raise InvalidTransitionError(
                "Cannot transition to 'processing': no paid payment found (a "
                "modification payment does not count) and payment method is not "
                "'cod', 'on_account' or 'not_paid'."
            )

    def _guard_cancelled_no_locked_batch(self, order: Order) -> None:
        """Guard: cannot cancel if order is in a locked ProductionBatch."""
        # Only check for orders with pickup_date and pickup_location
        if not order.pickup_date or not order.pickup_location_id:
            return

        try:
            from production.models import ProductionBatch

            locked_batch_exists = ProductionBatch.objects.filter(
                tenant=order.tenant,
                pickup_date=order.pickup_date,
                pickup_location_id=order.pickup_location_id,
                is_locked=True,
            ).exists()

            if locked_batch_exists:
                raise InvalidTransitionError(
                    "Cannot cancel order: it belongs to a locked production batch."
                )
        except ImportError:
            # ProductionBatch not available, skip guard
            pass

    def _trigger_side_effects(
        self,
        order: Order,
        old_status: str,
        new_status: str,
        skip_auto_invoice: bool = False,
        notify_customer: bool = True,
    ) -> None:
        """Trigger side-effects for a transition (non-blocking)."""
        # Demo tenants: suppress all automatic emails.
        # Email capture happens via the frontend modal instead.
        if order.tenant.is_demo:
            return

        # pending/failed -> processing: send confirmation emails.
        # notify_customer=False onderdrukt alleen de mails (de balie voert een
        # bestelling administratief in); factuur en omzet-inhaalslag lopen door.
        if old_status in ACTIVATING_FROM and new_status == "processing":
            from orders.services.order_creation_flow import should_send_processing_emails

            if notify_customer and should_send_processing_emails(order):
                self._send_processing_emails(order)
            if notify_customer:
                # Gemengde bestelling: recepten per mail zodra hij verwerkt is (betaald
                # of direct). Alleen recepten mailt ``rond_digitaal_af`` zelf.
                from orders.services.recept_mail import verstuur_recept_mails

                verstuur_recept_mails(order)
            if not skip_auto_invoice:
                self._auto_create_invoice(order)
            self._handle_late_revenue_catchup(order)

        # processing -> ready_pickup: klaar voor afhaal email
        if new_status == ORDER_STATUS_READY_PICKUP:
            self._send_ready_for_pickup_email(order)

        # processing -> ready_shipping: pakket verzonden email
        if new_status == ORDER_STATUS_READY_SHIPPING:
            self._send_shipped_email(order)

        # Afgehaald: aanvullende factuur die de kassa intussen inde, dicht en link weg.
        from orders.services.aanvullende_factuur import na_statuswissel

        na_statuswissel(order, new_status)

        # Kassabon: klant staat aan de balie, geen geannuleerd-/mislukt-mail.
        from orders.services.order_creation_flow import is_kassabon

        kassabon = is_kassabon(order)

        # pending -> failed: send payment failed email. Niet bij reserveer direct: daar
        # staat alles op het scherm en is het brood na de vastlegtijd weer vrij
        # (keuze van de productowner 15 nov 2026, docs/features/reserveer-direct.md).
        from orders.models.order import OrderCreatedVia

        reservering = order.created_via == OrderCreatedVia.VANDAAG_RESERVERING
        if old_status == "pending" and new_status == "failed" and not kassabon and not reservering:
            self._send_payment_failed_email(order)

        # * -> cancelled: send cancellation email + dagomzet-correctie.
        # notify_customer=False onderdrukt alleen de mail (systeem-annulering bij
        # pauzeren); de dagomzet-correctie moet altijd lopen.
        if new_status == "cancelled":
            if notify_customer and not kassabon:
                self._send_cancelled_email(order)
            self._handle_daily_revenue_correction(order)
            # Actiecode weer vrij voor dit e-mailadres (docs/features/actiecodes.md).
            from promotions.services.redemption import release_promo_for_cancelled_order

            release_promo_for_cancelled_order(order)

        # Kassa: een mislukte toonbankbetaling (pin geweigerd, QR verlopen) wordt nooit
        # alsnog die order; de kassa maakt bij een nieuwe poging een nieuwe order. Geef de
        # actiecode dan vrij, anders is een waardebon na één geweigerde pas "op"
        # (koude blik PLAN_KASSA_ACTIECODES, punt 1).
        if new_status == "failed" and order.fulfilment_type == "counter":
            from promotions.services.redemption import release_promo_for_cancelled_order

            release_promo_for_cancelled_order(order)

        # * -> refunded: dagomzet-correctie
        if new_status == ORDER_STATUS_REFUNDED:
            self._handle_daily_revenue_correction(order)

    def _send_processing_emails(self, order: Order) -> None:
        """Send order confirmation and bakery notification emails.

        Uses atomic database guards to prevent duplicate sends when the
        webhook is processed concurrently.

        Klant-bevestiging wordt per payment_method gekozen: ``on_account``
        gebruikt de zakelijke template (``send_order_confirmation_on_account``)
        met verzamelfactuur-uitleg, de rest gebruikt de standaard template.
        """
        from django.utils import timezone

        from orders.models import Order as OrderModel

        now = timezone.now()

        # Atomic guard: only proceeds if confirmation_email_sent_at is still NULL
        updated = OrderModel.objects.filter(
            pk=order.pk,
            confirmation_email_sent_at__isnull=True,
        ).update(confirmation_email_sent_at=now)

        if updated:
            try:
                from orders.services._order_confirmation_email import (
                    enqueue_order_confirmation,
                    enqueue_order_confirmation_on_account,
                )

                if order.payment_method == "on_account":
                    enqueue_order_confirmation_on_account(order)
                else:
                    enqueue_order_confirmation(order)
            except Exception:
                logger.exception("confirmation_email_failed", order_number=order.order_number)
        else:
            logger.warning(
                "duplicate_confirmation_email_prevented",
                order_number=order.order_number,
            )

        # Bakker-mail: skip voor staff-aangemaakte orders (de bakker maakte 'm
        # zelf aan en heeft geen self-notification nodig).
        from orders.services.order_creation_flow import should_send_baker_email

        if not should_send_baker_email(order):
            return

        # Atomic guard for bakery notification
        updated = OrderModel.objects.filter(
            pk=order.pk,
            bakery_notification_sent_at__isnull=True,
        ).update(bakery_notification_sent_at=now)

        if updated:
            try:
                from orders.services._order_status_email import (
                    enqueue_new_order_notification,
                )

                enqueue_new_order_notification(order)
            except Exception:
                logger.exception(
                    "bakery_notification_email_failed", order_number=order.order_number
                )
        else:
            logger.warning(
                "duplicate_bakery_notification_prevented",
                order_number=order.order_number,
            )

    def _auto_create_invoice(self, order: Order) -> None:
        """Auto-create and send invoice if customer requested one.

        Guards:
        - wants_invoice must be True
        - payment_method must not be on_account (handled by verzamelfactuur flow)
        - order must not already have an invoice (idempotency)

        Voor niet-Mollie orders (cod, not_paid) blijft de factuur in concept-
        status staan zolang er geen ``Payment(status="paid")`` is. Verzenden
        gebeurt dan handmatig of via de ``auto_send_invoices`` cron.

        Error in this side-effect must never block confirmation emails.
        """
        if (
            not order.wants_invoice
            or order.payment_method == "on_account"
            or order.invoice
            or order.is_intern
        ):
            return

        from django.utils import timezone

        from orders.services.accounting_payment_sync import flag_payment_pending
        from orders.services.invoice_autosend import has_billing_email
        from orders.services.invoice_email import send_invoice_email
        from orders.services.invoice_service import create_invoice_for_order

        try:
            invoice = create_invoice_for_order(order, order.tenant)
            auto_sent = False
            if invoice.is_paid:
                # Al voldaan bij aanmaak: EUR 0-cadeaufactuur (geen boekingsbetaling) of
                # door betaalde Payments gedekt (boeking al gevlagd in invoice_service).
                if has_billing_email(invoice):
                    auto_sent = send_invoice_email(invoice)
            elif order.payments.filter(status="paid").exists():
                invoice.is_paid = True
                invoice.paid_at = timezone.now()
                invoice.save(update_fields=["is_paid", "paid_at"])
                # E-mail-eis (geen per-klant toggle-gate op Pad A): alleen versturen
                # met e-mailadres, en alleen écht verstuurd telt als auto_sent.
                if has_billing_email(invoice):
                    auto_sent = send_invoice_email(invoice)
                # Boeking blijft voor elke betaalde factuur, los van de e-mail.
                flag_payment_pending(invoice)
            logger.info(
                "invoice_auto_created",
                extra={
                    "tenant_id": order.tenant_id,
                    "order_number": order.order_number,
                    "invoice_number": invoice.invoice_number,
                    "auto_sent": auto_sent,
                },
            )
        except Exception:
            logger.exception(
                "invoice_auto_create_failed",
                extra={
                    "tenant_id": order.tenant_id,
                    "order_number": order.order_number,
                },
            )

    def _send_payment_failed_email(self, order: Order) -> None:
        """Enqueue de 'betaling mislukt'-mail (klant). Zie ._order_status_email.

        De retry-link wordt in de renderer uit `order.tracking_token` herbouwd.
        """
        from orders.services._order_status_email import enqueue_payment_failed

        enqueue_payment_failed(order)

    def _send_shipped_email(self, order: Order) -> None:
        """Enqueue de 'pakket onderweg'-mail (klant). Zie ._order_status_email."""
        from orders.services._order_status_email import enqueue_order_shipped

        enqueue_order_shipped(order)

    def _send_ready_for_pickup_email(self, order: Order) -> None:
        """Enqueue ready-for-pickup email na transactie-commit (zie ._ready_for_pickup_email)."""
        from orders.services._ready_for_pickup_email import enqueue_ready_for_pickup

        enqueue_ready_for_pickup(order)

    def _handle_late_revenue_catchup(self, order: Order) -> None:
        """Boek een alsnog geactiveerde online order in de dagomzet van zijn eigen dag.

        De nachtrun genereert alleen van de laatst geboekte dag tot gisteren
        (``generate_daily_revenue``-command). Een order die pas ná die run wordt
        geactiveerd - de klant betaalt dagen later alsnog - valt buiten dat bereik
        en zou nooit geboekt worden. ``generate_daily_revenue`` is idempotent en
        maakt op een al gesynchroniseerde dag een plus-correctie, dus dit is veilig
        herhaalbaar. Vandaag slaan we over: die dag komt vanzelf in de nachtrun.
        Mag nooit falen; de mails en de status zijn belangrijker dan de boeking,
        die de volgende run alsnog wordt opgepakt.
        """
        if order.payment_method not in ("mollie", "bitcoin") or order.order_date is None:
            return

        from django.utils import timezone

        revenue_date = timezone.localtime(order.order_date).date()
        if revenue_date >= timezone.localdate():
            return

        try:
            from orders.services.daily_revenue import generate_daily_revenue

            generate_daily_revenue(order.tenant, revenue_date)
        except Exception:
            logger.exception(
                "late_revenue_catchup_failed",
                order_id=order.pk,
                revenue_date=str(revenue_date),
            )

    def _handle_daily_revenue_correction(self, order: Order) -> None:
        """Handle dagomzet-correctie bij annulering/refund. Mag niet falen."""
        if not order.daily_revenue:
            return
        try:
            from orders.services.daily_revenue_correction import (
                handle_order_cancellation_for_daily_revenue,
            )

            handle_order_cancellation_for_daily_revenue(order)
        except Exception:
            logger.exception(
                "daily_revenue_correction_failed",
                order_id=order.pk,
            )

    def _send_cancelled_email(self, order: Order) -> None:
        """Enqueue de 'bestelling geannuleerd'-mail (klant). Zie ._order_status_email.

        Alleen de mailweg; de dagomzet-correctie loopt via
        `_handle_daily_revenue_correction` en blijft ongemoeid.
        """
        from orders.services._order_status_email import enqueue_order_cancelled

        enqueue_order_cancelled(order)

    @staticmethod
    def get_allowed_transitions(current_status: str) -> list[str]:
        """
        Get list of allowed next statuses for a given current status.

        Args:
            current_status: The current order status

        Returns:
            List of valid target statuses (empty list for terminal statuses)
        """
        return TRANSITIONS.get(current_status, [])


def log_order_split(
    order: Order,
    child_orders: list[Order],
    actor: User | None = None,
) -> OrderStatusLog:
    """Schrijf een audit-marker in de order-statushistorie voor een split.

    Geen echte statusovergang: de parent behoudt zijn status, dus
    ``old_status == new_status``. De marker wordt in ``_status_logs.html``
    getoond als "Gesplitst in N deelorders: ..." via de ``via == "split"``-tak.
    Bewust GEEN transitie-validatie, ``order.save()`` of side-effects (mails);
    daarvoor is :meth:`OrderStatusService.transition` bedoeld.
    """
    from orders.models import OrderStatusLog

    numbers = ", ".join(f"#{child.order_number or child.id}" for child in child_orders)
    reason = f"Gesplitst in {len(child_orders)} deelorders: {numbers}"
    return OrderStatusLog.objects.create(
        order=order,
        old_status=order.status,
        new_status=order.status,
        actor=actor,
        via="split",
        reason=reason,
    )
