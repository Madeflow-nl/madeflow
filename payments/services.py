"""
Payment services for Mollie integration.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any, cast

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone
from mollie.api.client import Client as MollieClient
from mollie.api.error import Error as MollieError

from alerts.services import AlertService
from core.logging import get_logger
from orders.services.order_status import InvalidTransitionError, OrderStatusService
from payments.helpers.payment_threshold import requires_online_payment
from payments.models import Payment
from payments.payment_landing import land_dead_on_order, land_paid_on_order
from payments.pin_attempt import PinAttemptState, pin_attempt_state

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Order

logger = get_logger(__name__)

# Map Mollie status to our Payment status
# Note: Mollie uses "canceled" (1 L), we use "cancelled" (2 L's)
MOLLIE_STATUS_MAP = {
    "paid": "paid",
    "failed": "failed",
    "canceled": "cancelled",
    "expired": "expired",
    "open": "pending",
    "pending": "pending",
}

# Orderstatussen waarop een binnenkomende betaling niets hoeft te activeren: de
# order leeft al. Een kassatafel staat vanaf het openen op ``processing``
# (``not_paid``), dus de pin-webhook daarna is geen "geld zonder bestelling"
# (order 2026-2196). Ook geen terugval van klaar/afgerond naar ``processing``.
ORDER_STATUSES_ALREADY_ACTIVE = frozenset(
    {"processing", "ready_pickup", "ready_shipping", "completed"}
)


def _activate_paid_order(
    status_service: OrderStatusService, order: Order, *, amount: Decimal
) -> None:
    """Zet een betaalde order op ``processing``, of meld geld zonder bestelling.

    Leeft de order al (``ORDER_STATUSES_ALREADY_ACTIVE``), dan gebeurt er niets
    behalve een info-log. Lukt de transitie niet (bv. al geannuleerd), dan nooit
    stil laten: een warning in de logs leest niemand, en dan blijft er betaald
    geld zonder bestelling staan. De bakker beslist via de alert: alsnog leveren
    of terugbetalen.
    """
    if order.status in ORDER_STATUSES_ALREADY_ACTIVE:
        logger.info(
            "order_already_active_on_payment",
            order_number=order.order_number,
            current_status=order.status,
        )
        return
    if amount < (order.total or 0) and requires_online_payment(
        order.outstanding_balance, order.tenant
    ):
        # Te weinig betaald voor wat de order nu kost (bv. een oude betaallink na een
        # ophoging): niet in productie, de bakker beslist via de alert. Een verschil
        # onder de online-grens rekent de klant af bij het ophalen, zoals bij wijzigen.
        logger.warning(
            "order_underpaid_not_activated",
            order_number=order.order_number,
            outstanding=str(order.outstanding_balance),
        )
        AlertService.create_payment_without_activation_alert(order, amount=amount)
        return
    try:
        status_service.transition(order, "processing", via="webhook")
    except InvalidTransitionError:
        logger.warning(
            "order_transition_failed",
            order_number=order.order_number,
            current_status=order.status,
            target_status="processing",
        )
        AlertService.create_payment_without_activation_alert(order, amount=amount)


_PIN_METHOD = "pointofsale"


def _pin_state_before(payment: Payment) -> PinAttemptState | None:
    """De toestand van een pinpoging vóór een schrijfactie; ``None`` als het geen pin is."""
    if payment.method != _PIN_METHOD:
        return None
    return pin_attempt_state(payment)


def _record_pin_landing(
    payment: Payment, before: PinAttemptState | None, mollie_status: Any, source: str
) -> None:
    """Leg de overgang van een pinpoging vast die ``process_webhook`` zojuist schreef.

    ``before is None`` betekent: geen pinbetaling, dus geen logboek.
    """
    if before is None:
        return
    from payments.pin_attempt_log import record_pin_transition
    from payments.terminal_provider_mollie import mollie_verdict

    status = str(mollie_status or "")
    record_pin_transition(
        payment,
        before=before,
        source=source,
        verdict=mollie_verdict(status),
        detail={"provider_status": status},
        is_pin=True,
    )


def verify_mollie_api_key(api_key: str) -> bool:
    """Test een Mollie API-key live tegen Mollie. ``True`` = de key werkt.

    Waarheids-contract (fail-closed): elke fout - leeg, verkeerde key, geen
    netwerk, Mollie-fout - geeft ``False``. Doet een goedkope geauthenticeerde
    call (``methods.list``, leest de actieve betaalmethoden); raakt geen
    betaling/geld aan. Wordt gebruikt door de self-service key-UI in de
    onboarding-wizard zodat een kapotte key NOOIT wordt opgeslagen (geen
    vals-groen): alleen een geverifieerde key mag in ``tenant.mollie_api_key``.
    """
    if not api_key:
        return False
    client = MollieClient()
    client.set_api_key(api_key)
    try:
        client.methods.list()
    except Exception:  # noqa: BLE001 - elke fout = key werkt niet (fail-closed)
        return False
    return True


class RefundNotAllowedError(ValueError):
    """Raised when a refund is requested but the tenant/payment context forbids it."""


def _ordertaal_velden(order: Order) -> dict[str, str]:
    """`locale` voor de Mollie-betaalpagina in de ordertaal (COMMIT_80, 80C001).

    Iedere ordertaal, ook NL, krijgt alleen het veld `locale` (`payments/language.py`).
    Besluit 2026-11-09: NL stuurt expliciet `nl_NL`, omdat Mollie zonder locale
    de browsertaal kiest en daarmee ook het rekeningland bij overschrijving; een
    NL-klant krijgt zo altijd het Nederlandse rekeningnummer. Een onbekende taal
    weigert vóór de Mollie-call.
    """
    from payments.language import mollie_locale_fields

    language = getattr(order, "language", "nl") or "nl"
    return mollie_locale_fields("payments", language)


class PaymentService:
    """
    Service for creating and managing Mollie payments.
    """

    # Alleen voor pinbetalingen: wie het webhookpad aanriep, voor het logboek (ADR-0020).
    # Ook op de klasse, zodat een dienst die buiten ``__init__`` om is opgebouwd (tests)
    # een geldige bron heeft.
    pin_source: str = "webhook"

    def __init__(self, tenant: Tenant | None = None, *, pin_source: str = "webhook") -> None:
        """
        Initialize the Mollie client.

        Waarheids-contract (fail-closed, tenant-isolatie):
        - ``tenant is not None`` → ``tenant.mollie_api_key`` is VERPLICHT. Een
          tenant valt NOOIT terug op ``settings.MOLLIE_API_KEY``; dat zou geld/
          acties op het verkeerde Mollie-account zetten. Geen eigen key →
          ``ImproperlyConfigured``.
        - ``tenant is None`` (alleen platform/landing) → ``settings.MOLLIE_API_KEY``.

        Raises:
            ImproperlyConfigured: Als de vereiste key ontbreekt (tenant zonder
                eigen key, of ``tenant is None`` zonder globale key).
        """
        if tenant is not None:
            api_key = tenant.mollie_api_key
            if not api_key:
                raise ImproperlyConfigured(
                    f"Tenant {tenant} heeft geen eigen Mollie-key; betaling geweigerd "
                    "(geen globale fallback)."
                )
        else:
            api_key = settings.MOLLIE_API_KEY
            if not api_key:
                raise ImproperlyConfigured(
                    "MOLLIE_API_KEY must be set in settings to use PaymentService without a tenant"
                )
        self.client = MollieClient()
        self.client.set_api_key(api_key)
        self.pin_source = pin_source

    def create_payment(
        self,
        order: Order,
        redirect_url: str,
        webhook_url: str,
        amount: Decimal | None = None,
        description: str | None = None,
        *,
        sequence_type: str | None = None,
        mollie_customer_id: str | None = None,
        method: str | None = None,
        payment: Payment | None = None,
    ) -> tuple[Payment, str]:
        """
        Create a Mollie payment for an order.

        Args:
            order: The order to create a payment for.
            redirect_url: URL to redirect customer after payment.
            webhook_url: URL for Mollie to send status updates.
            amount: Bedrag dat afgerekend wordt. Default ``None`` = volledige
                ``order.total`` (normale checkout). Geef expliciet het verschil
                mee bij een bijbetaling op een wijziging, zodat de klant niet het
                volledige order-bedrag nogmaals betaalt.
            description: Mollie-omschrijving. Default ``None`` = "Bestelling X".
            sequence_type: ``"first"`` maakt van deze betaling meteen een
                machtiging bij Mollie (automatische incasso op een vaste
                bestelling). Default ``None`` = een gewone losse betaling,
                exact het bestaande gedrag.
            mollie_customer_id: het Mollie-klant-id waar de machtiging aan
                hangt. Verplicht samen met ``sequence_type``; zonder klant kan
                Mollie geen mandaat vastleggen.
            method: dwingt één betaalmethode af (bv. ``"ideal"``). Default
                ``None`` = Mollie toont zijn eigen keuzescherm.
            payment: een vooraf aangemaakt ``Payment``-record voor deze order
                (``pending``, zonder Mollie-id, met precies het af te rekenen
                bedrag). Nodig als er vóór de Mollie-call al iets aan moet hangen,
                zoals een machtiging, zodat een snelle webhook die koppeling ziet.
                Default ``None`` = hier een nieuw record aanmaken, het bestaande gedrag.

        Returns:
            Tuple of (Payment record, Mollie checkout URL).

        Raises:
            ValueError: Als het af te rekenen bedrag (``charge``) EUR 0 of minder
                is; zo'n order hoort via ``settle_zero_amount_order`` te lopen.
            SatsOrderBitcoinOnly (een ValueError): de order heeft een sats-korting
                die nog met bitcoin betaald moet worden.
            MollieError: If the Mollie API call fails.
            ValueError: als ``sequence_type`` is gegeven zonder
                ``mollie_customer_id``. Fail-closed: een first-betaling zonder
                klant levert wel geld maar geen machtiging op, en dat verschil
                zou pas maanden later opvallen.
        """
        if sequence_type is not None and not mollie_customer_id:
            raise ValueError(
                "create_payment: sequence_type vereist een mollie_customer_id, "
                "anders legt Mollie geen machtiging vast."
            )
        # Sats-korting: alleen bitcoin (docs/features/actiecodes.md). Centrale grendel voor elke
        # Mollie-betaling, vóór er een record ontstaat; de bitcoinpaden lopen hier niet langs.
        from promotions.services.policy import refuse_non_bitcoin_payment

        refuse_non_bitcoin_payment(order)

        # Bedrag dat we daadwerkelijk afrekenen (zie ``amount`` in de docstring).
        charge = order.total if amount is None else amount

        # Fail-closed: een af te rekenen bedrag van EUR 0 (of minder) hoort niet
        # bij Mollie terecht te komen; die maakt dan een onbetaalbare betaling die
        # verloopt en de order in limbo laat. EUR 0-orders lopen via de EUR 0-settle
        # (settle_zero_amount_order). Guard op ``charge`` (respecteert de amount-
        # override), niet op ``order.total``, zodat ook een EUR 0-bijbetaling faalt.
        # Vóór het Payment-record, zodat er geen lege pending-rij achterblijft.
        if charge <= 0:
            raise ValueError(
                "create_payment aangeroepen voor EUR 0; EUR 0-orders horen via de "
                "EUR 0-settle te lopen (settle_zero_amount_order)."
            )

        # Format amount as required by Mollie: {"currency": "EUR", "value": "25.00"}
        amount_value = f"{charge:.2f}"
        # Vóór het Payment-record: een onbekende ordertaal laat geen pending-rij achter.
        taal_velden = _ordertaal_velden(order)

        if payment is None:
            # Create Payment record first (for debugging if API fails)
            payment = Payment.objects.create(
                order=order,
                amount=charge,
                status="pending",
            )
        elif (
            payment.order_id != order.pk
            or payment.status != "pending"
            or payment.mollie_payment_id
            or payment.amount != charge
        ):
            # Fail-closed: nooit een Mollie-betaling aan een vreemd of al gebruikt record hangen.
            raise ValueError(
                "create_payment: vooraf aangemaakte betaling past niet bij deze order."
            )

        try:
            # Create payment at Mollie
            mollie_payment = self.client.payments.create(
                {
                    "amount": {
                        "currency": "EUR",
                        "value": amount_value,
                    },
                    "description": description or f"Bestelling {order.order_number}",
                    "redirectUrl": redirect_url,
                    "webhookUrl": webhook_url,
                    "metadata": {
                        "order_number": order.order_number,
                    },
                    **(
                        {"sequenceType": sequence_type, "customerId": mollie_customer_id}
                        if sequence_type is not None
                        else {}
                    ),
                    **({"method": method} if method else {}),
                    **taal_velden,
                }
            )

            # Update payment record with Mollie ID
            payment.mollie_payment_id = mollie_payment.id
            payment.save(update_fields=["mollie_payment_id", "updated_at"])

            checkout_url = mollie_payment.checkout_url

            logger.info(
                "mollie_payment_created",
                order_number=order.order_number,
                mollie_id=mollie_payment.id,
                amount=amount_value,
            )

            return payment, checkout_url

        except MollieError as e:
            logger.error(
                "mollie_payment_create_failed",
                order_number=order.order_number,
                error=str(e),
            )
            raise

    def get_pending_checkout_url(self, order: Order) -> str | None:
        """Haal de checkout_url op van de meest recente pending Mollie-payment van een order.

        Waarheids-contract (fail-open, replay-pad): dit voedt de idempotency-replay in
        de webshop-checkout, waar een dubbele submit de bestaande betaallink moet
        terugkrijgen. Robuustheid boven volledigheid: een lookup-fout mag de replay
        nooit laten crashen, dus élke afwijking geeft ``None`` en de order-data komt
        zonder ``checkout_url`` terug.

        Geeft ``None`` bij: geen pending payment met ``mollie_payment_id``; een payment
        zonder ``checkout_url`` bij Mollie; of élke Mollie-/lookup-fout (met een
        ``idempotency_mollie_lookup_failed``-warning, zodat het spoor bewaard blijft).
        """
        pending_payment = (
            order.payments.filter(status="pending", mollie_payment_id__isnull=False)
            .order_by("-created_at")
            .first()
        )
        if not pending_payment:
            return None
        try:
            # filter mollie_payment_id__isnull=False garandeert non-None
            mollie_payment = self.client.payments.get(cast(str, pending_payment.mollie_payment_id))
            return mollie_payment.checkout_url or None
        except Exception:  # noqa: BLE001 - fail-open: replay mag nooit crashen
            logger.warning(
                "idempotency_mollie_lookup_failed",
                order_number=order.order_number,
            )
            return None

    def process_webhook(
        self,
        mollie_payment_id: str,
        *,
        verified_payment: Any | None = None,
        pin_source: str | None = None,
    ) -> Payment:
        """
        Process a Mollie webhook callback.

        Verifies the payment status with Mollie API and updates the Payment record.

        Args:
            mollie_payment_id: The Mollie payment ID from the webhook.
            pin_source: Alleen voor een pinbetaling: wie dit pad aanriep (webhook, poll
                of cleanup); komt in het logboek van de pinpoging (ADR-0020). Leeg =
                de bron waarmee deze dienst is aangemaakt.

        Returns:
            The updated Payment record.

        Raises:
            Payment.DoesNotExist: If no Payment with this mollie_payment_id exists.
            MollieError: If the Mollie API call fails.
        """
        logger.info("mollie_webhook_received", mollie_payment_id=mollie_payment_id)

        with transaction.atomic():
            # Serialiseer verwerking; laat Refund-FKs vanuit de cash-route toe.
            payment = Payment.objects.select_for_update(no_key=True).get(
                mollie_payment_id=mollie_payment_id
            )

            # Een vooraf opgehaald object komt alleen uit het responseverliespad,
            # na tenantgebonden adoptie. Anders altijd zelf bij Mollie verifiëren.
            mollie_payment = verified_payment
            if mollie_payment is None:
                mollie_payment = self.client.payments.get(mollie_payment_id)
            mollie_status = mollie_payment.status

            # Store raw Mollie response for debugging
            # Convert to strings to ensure JSON serializable
            method_value = getattr(mollie_payment, "method", None)
            paid_at_value = getattr(mollie_payment, "paid_at", None)
            payment.metadata = {
                "mollie_status": str(mollie_status) if mollie_status else None,
                "mollie_id": str(mollie_payment.id) if mollie_payment.id else None,
                "method": str(method_value) if method_value else None,
                "paid_at": str(paid_at_value) if paid_at_value else None,
            }

            # Map Mollie status to our status
            new_status = MOLLIE_STATUS_MAP.get(mollie_status, "pending")

            # Idempotent: terminal statuses are never overwritten.
            # "refunded" is bewust weggelaten (Optie B, COMMIT_3): Payment.status
            # blijft "paid" ook na refund; refund-state leeft in Refund-records.
            terminal_statuses = {"paid", "failed", "cancelled", "expired"}
            if payment.status in terminal_statuses:
                logger.info(
                    "mollie_webhook_ignored_terminal_status",
                    mollie_payment_id=mollie_payment_id,
                    current_status=payment.status,
                    mollie_status=mollie_status,
                )
                payment.save(update_fields=["metadata", "updated_at"])
                if payment.order_id is not None:
                    from recurring_orders.services.checkout_activation import (
                        schedule_checkout_intent_outcome,
                    )

                    schedule_checkout_intent_outcome(payment.order_id, payment.status)
            else:
                # Update status
                old_status = payment.status
                # Pinpoging: toestand van vóór de schrijfactie, voor het logboek. Hier
                # bepaald omdat de paid-tak hieronder ``method`` overschrijft.
                pin_before = _pin_state_before(payment)
                payment.status = new_status

                # If paid, set paid_at and method
                if new_status == "paid":
                    payment.paid_at = timezone.now()
                    payment.method = getattr(mollie_payment, "method", "") or ""

                payment.save()
                _record_pin_landing(
                    payment, pin_before, mollie_status, pin_source or self.pin_source
                )

                logger.info(
                    "payment_status_changed",
                    mollie_payment_id=mollie_payment_id,
                    old_status=old_status,
                    new_status=new_status,
                )

                # Update order status via OrderStatusService (handles side-effects like emails)
                order = payment.order
                if order is None:
                    # Dit is het Mollie-orderpad; factuurbetalingen komen binnen
                    # via views_invoice_webhook (Mollie) of het BTCPay-pad. Een
                    # payment zonder order hoort hier niet: status is al
                    # vastgelegd, we doen geen order-side-effects.
                    logger.warning(
                        "mollie_webhook_payment_without_order",
                        mollie_payment_id=mollie_payment_id,
                        payment_id=payment.pk,
                    )
                    return payment

                # COMMIT_13: dispatch naar pending-modification flow als deze payment
                # bij een wijziging hoort (klant betaalt het verschil online).
                # Skip de Order.status-transitie in dat geval - status blijft ongewijzigd.
                if order.pending_payment_id == mollie_payment_id:
                    from payments.services_modification import (
                        handle_webhook_for_pending_modification,
                    )

                    handle_webhook_for_pending_modification(order, new_status)
                    self._sync_refunds_safely(payment)
                    return payment

                status_service = OrderStatusService()

                if new_status == "paid" and getattr(payment, "mandate_request", None):
                    # Eerste betaling van een machtiging: die betaling IS de
                    # machtiging bij Mollie. De logica leeft in
                    # services_direct_debit; hier alleen het haakje. Daarna loopt
                    # de gewone order-transitie hieronder ongewijzigd door.
                    from payments.services_direct_debit import handle_first_payment_paid

                    handle_first_payment_paid(payment, mollie_payment)

                # Wat er met de order gebeurt bij betaald of dood staat op één plek, voor
                # elke aanbieder gelijk (ADR-0020, regel 7).
                if new_status == "paid":
                    land_paid_on_order(status_service, order, payment)
                elif new_status in ("failed", "expired", "cancelled"):
                    land_dead_on_order(status_service, order, payment)

                from recurring_orders.services.checkout_activation import (
                    schedule_checkout_intent_outcome,
                )

                schedule_checkout_intent_outcome(order.pk, payment.status)

            # Refund-state syncen los van payment-status. Mollie stuurt
            # dezelfde webhook-URL voor refund-overgangen (id=tr_*); we hebben
            # geen losse refund-webhook nodig. Sync is no-op als er geen
            # non-terminal Refund-records hangen. Faalt nooit de webhook.
            self._sync_refunds_safely(payment)

        return payment

    def _sync_refunds_safely(self, payment: Payment) -> None:
        """Trigger RefundService.sync_from_mollie binnen webhook-flow.

        Exceptions worden gelogd maar niet doorgeven; de webhook moet altijd
        200 OK terug zodat Mollie hem niet eindeloos retrypt voor refund-fouten.
        """
        try:
            from payments.payment_target import payment_tenant
            from payments.refund_service import RefundService

            tenant = payment_tenant(payment)
            if tenant.is_demo:
                return
            # Tenant zonder eigen Mollie-key kan sowieso geen refund syncen
            # (RefundService weigert te construeren). Sla over i.p.v. een
            # gegarandeerde RefundKeyMissingError naar Sentry te loggen.
            # Komt voor bij gedeelde test-keys (feature-server, kassa-QR).
            if not tenant.mollie_api_key:
                return
            RefundService(tenant=tenant).sync_from_mollie(payment)
        except Exception:
            logger.exception(
                "refund_sync_in_webhook_failed",
                mollie_payment_id=payment.mollie_payment_id,
            )

    def create_refund(self, payment: Payment, reason: str = "") -> Payment:
        """Thin wrapper rond ``RefundService.initiate`` voor backward-compat.

        Optie B (COMMIT_3): ``Payment.status`` blijft ``paid`` ook na refund.
        Een ``Refund``-record houdt de status bij. Bestaande callers (zoals
        ``OrderCancelService.refund_only``) blijven dit pad gebruiken.

        Args:
            payment: De paid Mollie-payment om te refunden.
            reason: Optionele reden (komt in de Mollie ``description``).

        Returns:
            De ``Payment`` zelf, ongewijzigd. De refund-state leeft in
            ``payment.refunds`` (zie ``payments.models.Refund``).

        Raises:
            RefundNotAllowedError: bij demo-tenant.
            RefundAlreadyExistsError: als er al een active refund hangt.
            ValueError: bij niet-paid payment of ontbrekend mollie_payment_id.
            MollieError: bij API-fout.
        """
        from payments.payment_target import payment_tenant

        tenant = payment_tenant(payment)
        if tenant.is_demo:
            raise RefundNotAllowedError("Refund disabled voor demo-tenant.")

        if payment.status != "paid":
            raise ValueError(
                f"Cannot refund payment with status '{payment.status}'. "
                f"Only paid payments can be refunded."
            )

        if not payment.mollie_payment_id:
            raise ValueError("Cannot refund payment without mollie_payment_id.")

        from payments.refund_service import RefundService

        RefundService(tenant=tenant).initiate(payment, reason=reason)
        return payment
