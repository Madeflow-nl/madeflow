"""Mollie-kant van automatische incasso op vaste bestellingen.

Bevat alles wat met het Mollie-profiel, de machtiging en de afschrijving te
maken heeft. Eigen module naast ``payments/services.py``: dat bestand draagt al
het hele betaal-lifecycle en mag niet verder groeien.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.cache import cache
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop
from mollie.api.client import Client as MollieClient

from core.logging import get_logger

if TYPE_CHECKING:
    from core.models import Tenant
    from customers.models import Customer
    from payments.models import DirectDebitMandate

logger = get_logger(__name__)

#: Hoe lang het antwoord van Mollie over het profiel blijft staan. Een uur: het
#: verandert zelden en de check zit in een pad dat de bakker vaak opent.
DIRECT_DEBIT_READY_TTL = 60 * 60

#: De twee methodes die het profiel moet kunnen: iDEAL voor de eerste betaling
#: (dat is de machtiging) en SEPA-incasso voor de maandelijkse afschrijving.
#: Mollie houdt daar twee aparte lijsten voor bij, en zet elke methode in de
#: lijst waar hij thuishoort: iDEAL bij "first", SEPA-incasso bij "recurring".
#: Alleen in de first-lijst kijken vindt SEPA-incasso dus nooit, en dan zou de
#: poort permanent dicht blijven terwijl het profiel in orde is.
_REQUIRED_FIRST = "ideal"
_REQUIRED_CHARGE = "directdebit"


def _method_ids(methods: Any) -> set[str]:
    """Haal de methode-codes uit een Mollie-methodenlijst.

    De client geeft resource-objecten met een ``id``; sommige versies geven
    dicts. Beide vormen worden gelezen, alles wat geen code oplevert valt weg.
    """
    ids: set[str] = set()
    for method in methods:
        code = getattr(method, "id", None)
        if code is None and isinstance(method, dict):
            code = method.get("id")
        if isinstance(code, str):
            ids.add(code)
    return ids


def ensure_mollie_customer(customer: Customer, tenant: Tenant) -> str:
    """Geef het Mollie-klant-id van deze klant; maak hem aan als hij nog niet bestaat.

    Waarheids-contract: idempotent. Staat er al een id op de klant, dan raakt
    deze functie Mollie niet aan. Anders wordt er precies één klant aangemaakt
    en het id opgeslagen. Een machtiging hangt bij Mollie aan de klant, niet aan
    de betaling; zonder dit id kan er later niets afgeschreven worden.

    Fail-closed: zonder eigen Mollie-key van de bakkerij gooit ``PaymentService``
    ``ImproperlyConfigured`` en komt er geen klant en geen id.
    """
    if customer.mollie_customer_id:
        return customer.mollie_customer_id

    from payments.services import PaymentService

    service = PaymentService(tenant=tenant)
    mollie_customer = service.client.customers.create(
        {
            "name": customer.name or "Klant",
            "email": customer.email or "",
        }
    )
    customer.mollie_customer_id = mollie_customer.id
    customer.save(update_fields=["mollie_customer_id", "updated_at"])
    logger.info(
        "mollie_customer_created",
        extra={"tenant_id": tenant.pk, "customer_id": customer.pk},
    )
    return str(customer.mollie_customer_id)


def verify_direct_debit_ready(tenant: Tenant) -> bool:
    """Kan het Mollie-profiel van deze bakkerij een machtiging aanmaken?

    Waarheids-contract (fail-closed): ``True`` betekent dat Mollie op dit moment
    ``ideal`` aanbiedt om de machtiging mee op te halen, en ``directdebit`` om
    mee af te schrijven. Elke andere uitkomst is ``False``: geen eigen key, een
    Mollie-fout, geen netwerk, of een profiel dat een van beide mist. De
    functie muteert niets en kost hoogstens één Mollie-call per uur per
    bakkerij (gecachet, key op tenant-id).
    """
    cache_key = f"direct_debit_ready:{tenant.pk}"
    cached = cache.get(cache_key)
    if cached is not None:
        return bool(cached)

    api_key = getattr(tenant, "mollie_api_key", "") or ""
    if not api_key:
        cache.set(cache_key, False, DIRECT_DEBIT_READY_TTL)
        return False

    client = MollieClient()
    client.set_api_key(api_key)
    try:
        eerste = _method_ids(client.methods.list(sequenceType="first"))
        afschrijven = _method_ids(client.methods.list(sequenceType="recurring"))
    except Exception:  # noqa: BLE001 - elke fout = niet klaar (fail-closed)
        logger.warning("direct_debit_profile_check_failed", extra={"tenant_id": tenant.pk})
        cache.set(cache_key, False, DIRECT_DEBIT_READY_TTL)
        return False

    # SEPA-incasso in eender welke van de twee lijsten: waar Mollie hem precies
    # zet is hun keuze, en daar willen we niet van afhangen.
    ready = _REQUIRED_FIRST in eerste and _REQUIRED_CHARGE in (eerste | afschrijven)
    cache.set(cache_key, ready, DIRECT_DEBIT_READY_TTL)
    return ready


ACTIVATE_ACTIVATED = "activated"
ACTIVATE_ALREADY = "already"
ACTIVATE_NO_MANDATE_ID = "no_mandate_id"
ACTIVATE_MISMATCH = "mismatch"


def is_mandate_first_order(order: Any) -> bool:
    """Is dit de eerste bestelling van een machtiging-aanvraag?

    Zulke bestellingen krijgen bewust NIET de gewone "betaling mislukt"-mail en
    niet de retry-pagina: die maakt een losse betaling (``oneoff``) en dan komt
    er nooit een machtiging uit. De klant krijgt in plaats daarvan de
    bevestiglink opnieuw.

    Een eerste bestelling uit de webshop-checkout telt hier niet mee: dat is een
    gewone bestelling met een herhaalwens ernaast, en daar horen de mislukt-mail
    en de retry juist wel bij (``payments/services_direct_debit_checkout.py``).
    """
    from payments.services_direct_debit_checkout import is_checkout_first_payment

    return any(
        getattr(payment, "mandate_request", None) is not None
        and not is_checkout_first_payment(payment)
        for payment in order.payments.all()
    )


def activate_mandate(payment: Any, mollie_payment: Any) -> str:
    """Maak de machtiging geldig nu de eerste betaling betaald is.

    Waarheids-contract:
    - Het ``mollie_mandate_id`` komt uit het bij Mollie OPGEHAALDE payment-object
      (``mollie_payment.mandate_id``), nooit uit de webhook-body of uit
      ``payment.metadata``. Een webhook-body is vervalsbaar.
    - Ontbreekt dat id, dan wordt het mandaat ``failed`` en komt er een melding
      voor de bakker: er is wel betaald maar er is geen machtiging, en dat moet
      iemand zien. De herhaling blijft inactief.
    - Een mandaat dat niet meer op ``pending`` staat wordt niet aangeraakt
      (``already``); een tweede webhook of een betaling na een intrekking zet
      hem dus nooit terug op geldig.
    - Hoort het mandaat bij een andere tenant dan de betaling, dan gebeurt er
      niets (``mismatch``) plus een waarschuwing.
    """
    from payments.models import DirectDebitMandate

    mandate = getattr(payment, "mandate_request", None)
    if mandate is None:
        return ACTIVATE_MISMATCH
    if mandate.status != DirectDebitMandate.STATUS_PENDING:
        return ACTIVATE_ALREADY

    order = payment.order
    if order is not None and order.tenant_id != mandate.tenant_id:
        logger.warning(
            "mandate_activate_tenant_mismatch",
            extra={"mandate_id": mandate.pk, "payment_id": payment.pk},
        )
        return ACTIVATE_MISMATCH

    mandate_id = getattr(mollie_payment, "mandate_id", None) or ""
    if not mandate_id:
        mandate.status = DirectDebitMandate.STATUS_FAILED
        mandate.last_failure_at = timezone.now()
        mandate.last_failure_reason = "Mollie gaf geen machtiging terug bij de eerste betaling."
        mandate.save(
            update_fields=["status", "last_failure_at", "last_failure_reason", "updated_at"]
        )
        _alert_no_mandate(mandate)
        return ACTIVATE_NO_MANDATE_ID

    mandate.mollie_mandate_id = str(mandate_id)
    mandate.status = DirectDebitMandate.STATUS_VALID
    mandate.confirmed_at = timezone.now()
    mandate.save(update_fields=["mollie_mandate_id", "status", "confirmed_at", "updated_at"])
    return ACTIVATE_ACTIVATED


def _alert_no_mandate(mandate: Any) -> None:
    """Meld de bakker dat er betaald is zonder dat er een machtiging kwam."""
    from alerts.services import AlertService

    AlertService.create(
        tenant=mandate.tenant,
        alert_type="direct_debit_mandate_failed",
        title="Machtiging niet vastgelegd",
        message=(
            f"{mandate.customer.name} heeft de eerste bestelling betaald, maar Mollie gaf "
            "geen machtiging terug. De vaste bestelling staat nog stil."
        ),
        related_object_type="customer",
        related_object_id=mandate.customer_id,
    )


def handle_first_payment_paid(payment: Any, mollie_payment: Any) -> str:
    """Machtiging geldig maken en de vaste bestelling aanzetten.

    Waarheids-contract: alleen bij ``activated`` gaat de herhaling aan en krijgt
    de klant een account. Bij ``no_mandate_id`` is er wel betaald maar is er geen
    machtiging: de herhaling blijft stil en de bakker krijgt een melding (zie
    ``activate_mandate``). Idempotent via de mandaat-status, dus een tweede
    webhook doet niets.
    """
    from payments.models import DirectDebitMandate
    from payments.services_direct_debit_checkout import (
        is_checkout_first_payment,
        record_awaiting_mandate_id,
    )

    wachtend = getattr(payment, "mandate_request", None)
    if wachtend is not None and wachtend.status == DirectDebitMandate.STATUS_AWAITING_ACTIVATION:
        # Gast uit de checkout: alleen het Mollie-id vastleggen. Account, herhaling en
        # mail wachten op de klik in de mail (R1).
        return record_awaiting_mandate_id(payment, mollie_payment)
    if wachtend is not None and wachtend.status == DirectDebitMandate.STATUS_REVOKED:
        # Lokaal al ingetrokken voordat Mollie het mandaat-id gaf: nu meteen bij Mollie weg.
        from payments.services_direct_debit_revoke import revoke_late_mandate

        if revoke_late_mandate(payment, mollie_payment):
            return ACTIVATE_ALREADY

    resultaat = activate_mandate(payment, mollie_payment)
    if resultaat != ACTIVATE_ACTIVATED:
        return resultaat

    from recurring_orders.services.mandate import (
        activate_schedule_after_mandate,
        ensure_customer_account_for_mandate,
        log_mandate_activity,
        notify_tenant_mandate_confirmed,
        send_mandate_confirmed_mail,
    )

    mandate = payment.mandate_request
    account, nieuw = ensure_customer_account_for_mandate(mandate)
    activate_schedule_after_mandate(mandate)
    # Alleen bij een vers account gaat de wachtwoord-link mee: dat account heeft
    # geen bruikbaar wachtwoord, dus zonder die link kan de klant nooit inloggen.
    password_url = _password_set_url(account) if (nieuw and account is not None) else ""
    if not is_checkout_first_payment(payment):
        # Een ingelogde klant uit de checkout kreeg zijn orderbevestiging al; zijn
        # machtiging hangt aan geen herhaling, dus deze mail zou leeg zijn.
        send_mandate_confirmed_mail(mandate, password_url)
        notify_tenant_mandate_confirmed(mandate)
    # Bij een checkout-eerste-betaling meldt de checkoutwens de bakker pas als de vaste
    # bestelling echt loopt (checkout_activation); anders "loopt" terwijl hij nog kan
    # mislukken (koude blik 5 okt).
    log_mandate_activity(mandate, None, "recurring_mandate_confirmed")
    return resultaat


def _password_set_url(account: Any) -> str:
    """De wachtwoord-instel-link voor een vers klantaccount.

    Zelfde bouwsteen als ``accounts.services.send_password_link``: het token
    hoort bij deze gebruiker en is maar één keer te maken, dus de link wordt hier
    gemaakt en meegegeven aan de mail-renderer.
    """
    from django.contrib.auth.tokens import default_token_generator
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode

    uid = urlsafe_base64_encode(force_bytes(account.user.pk))
    token = default_token_generator.make_token(account.user)
    return f"{account.tenant.get_shop_url()}/account/wachtwoord-instellen/{uid}/{token}/"


#: Bovengrens per automatische afschrijving. Boven dit bedrag laat het systeem de
#: bakker zelf kijken: een uitschieter is vaker een fout dan een grote bestelling,
#: en een onterechte incasso kost meer dan een dag wachten.
MAX_CHARGE_AMOUNT = Decimal("1000.00")

#: Hoeveel dagen na de factuurmail er wordt afgeschreven. De mail is de
#: vooraankondiging; twee dagen geeft de klant tijd om te reageren.
CHARGE_DELAY_DAYS = 2

CHARGE_CHARGED = "charged"
CHARGE_NO_MANDATE = "no_mandate"
CHARGE_ZERO_AMOUNT = "zero_amount"
CHARGE_OVER_LIMIT = "over_limit"
CHARGE_ALREADY_PAID = "already_paid"
CHARGE_PENDING_EXISTS = "pending_exists"
CHARGE_GATE_CLOSED = "gate_closed"
CHARGE_ERROR = "error"


@dataclass
class ChargeStats:
    """Wat een afschrijfronde heeft gedaan."""

    charged: int = 0
    skipped: int = 0
    errors: int = 0


def valid_mandate_for(customer: Any) -> Any:
    """Het lopende, geldige mandaat van deze klant, of None."""
    from payments.models import DirectDebitMandate

    return (
        DirectDebitMandate.objects.filter(
            customer=customer,
            tenant=customer.tenant,
            status=DirectDebitMandate.STATUS_VALID,
        )
        .exclude(mollie_mandate_id="")
        .first()
    )


def invoice_will_be_debited(invoice: Any) -> bool:
    """Wordt deze factuur straks automatisch afgeschreven?

    Waarheids-contract: dezelfde voorwaarden als ``charge_invoice_via_mandate``,
    zonder de dingen die pas op het afschrijfmoment gelden (een lopende betaling,
    de twee dagen). Dat is bewust één functie: de factuurmail is de
    vooraankondiging, dus die mag nooit iets anders beloven dan wat er twee dagen
    later gebeurt.

    Muteert niets en doet geen enkele externe call: hij draait ook in de
    mail-worker.
    """
    tenant = invoice.tenant
    if not getattr(tenant, "direct_debit_enabled", False):
        return False
    if invoice.is_paid:
        return False

    customer = _customer_for_invoice(invoice)
    if customer is None or not customer.mollie_customer_id:
        return False

    mandate = valid_mandate_for(customer)
    if mandate is None or mandate.tenant_id != tenant.pk:
        return False

    bedrag = invoice.total_incl_vat or Decimal("0.00")
    return Decimal("0.00") < bedrag <= MAX_CHARGE_AMOUNT


def pending_direct_debit_qs(invoice_ids: Any = None) -> Any:
    """Openstaande incasso-betalingen: factuur-doel MET een machtiging eraan.

    Het onderscheid is nodig omdat BTCPay ook een ``Payment`` met een factuur als
    doel op ``pending`` zet (``payments/services_btcpay.py``). Zonder dit filter
    zou een half afgebroken bitcoin-betaling bij een bakkerij zonder incasso de
    chip "Incasso onderweg" tonen en de factuur uit de herinneringsladder houden.
    De FK is het harde onderscheid: alleen een afschrijving zet hem.
    """
    from payments.models import Payment

    qs = Payment.objects.filter(
        invoice__isnull=False,
        status="pending",
        direct_debit_mandate__isnull=False,
    )
    if invoice_ids is not None:
        qs = qs.filter(invoice_id__in=invoice_ids)
    return qs


def has_pending_direct_debit(invoice: Any) -> bool:
    """Loopt er een automatische afschrijving op deze factuur?"""
    return bool(pending_direct_debit_qs([invoice.pk]).exists())


def open_mandate_for(customer: Any) -> DirectDebitMandate | None:
    """Het lopende mandaat van deze klant (``pending`` of ``valid``), of None.

    Eén machtiging per klant dekt al zijn vaste bestellingen; de partial unique
    op het model bewaakt dat. Deze lookup is de zachte kant ervan: wie hem
    gebruikt hoeft nooit op een IntegrityError te wachten.
    """
    from payments.models import DirectDebitMandate

    mandate: DirectDebitMandate | None = DirectDebitMandate.objects.filter(
        customer=customer,
        tenant=customer.tenant,
        status__in=DirectDebitMandate.OPEN_STATUSES,
    ).first()
    return mandate


def charge_invoice_via_mandate(invoice: Any) -> str:
    """Schrijf één factuur automatisch af, of zeg waarom niet.

    Waarheids-contract (elke uitkomst is een van de ``CHARGE_*``-constanten):
    - ``gate_closed``: de bakkerij neemt automatische incasso niet af.
    - ``already_paid``: de factuur staat al op betaald.
    - ``no_mandate``: geen geldige machtiging (of geen Mollie-mandaat-id).
    - ``zero_amount``: nul of minder; daar hoort geen betaling bij.
    - ``over_limit``: boven ``MAX_CHARGE_AMOUNT``; de bakker krijgt een melding
      en de klant houdt zijn gewone betaallink.
    - ``pending_exists``: er loopt al een afschrijving voor deze factuur.
    - ``error``: Mollie deed het niet; de volgende ronde probeert het opnieuw.
    - ``charged``: er staat een ``Payment`` met een Mollie-betaling van het type
      ``recurring``.

    De betaling hangt aan de FACTUUR, niet aan een bestelling: een maandfactuur
    dekt meerdere bestellingen en ``Payment`` staat precies één doel toe.
    """
    from payments.models import Payment

    tenant = invoice.tenant
    if not getattr(tenant, "direct_debit_enabled", False):
        return CHARGE_GATE_CLOSED
    if invoice.is_paid:
        return CHARGE_ALREADY_PAID

    customer = invoice.customer if hasattr(invoice, "customer") else None
    if customer is None:
        customer = _customer_for_invoice(invoice)
    if customer is None:
        return CHARGE_NO_MANDATE

    mandate = valid_mandate_for(customer)
    if mandate is None or mandate.tenant_id != tenant.pk:
        return CHARGE_NO_MANDATE

    bedrag = invoice.total_incl_vat or Decimal("0.00")
    if bedrag <= 0:
        return CHARGE_ZERO_AMOUNT
    if bedrag > MAX_CHARGE_AMOUNT:
        _alert_over_limit(invoice, bedrag)
        return CHARGE_OVER_LIMIT

    # Een legacybetaling heeft geen intentiestatus en kan dus niet veilig worden
    # geadopteerd. Een nieuwe incassointentie hieronder juist wel.
    if Payment.objects.filter(
        invoice=invoice, status="pending", provider_creation_status=""
    ).exists():
        return CHARGE_PENDING_EXISTS

    from payments.services import PaymentService

    try:
        service = PaymentService(tenant=tenant)
    except Exception as exc:  # noqa: BLE001 - configuratiefout stopt de ronde niet
        logger.warning(
            "invoice_direct_debit_setup_failed",
            extra={"invoice": invoice.invoice_number, "fout": str(exc)},
        )
        return CHARGE_ERROR

    from payments.services_direct_debit_intent import submit_direct_debit_intent

    result = submit_direct_debit_intent(invoice, tenant, customer, mandate, bedrag, service)
    if result == CHARGE_CHARGED:
        _log_charge(invoice, bedrag)
    return result


def _customer_for_invoice(invoice: Any) -> Any:
    """De klant achter een factuur, via de eerste gekoppelde bestelling."""
    order = invoice.orders.select_related("customer").first()
    return order.customer if order is not None else None


def _log_charge(invoice: Any, bedrag: Decimal) -> None:
    from core.services.activity_log import log_activity

    try:
        log_activity(
            tenant=invoice.tenant,
            actor=None,
            action="invoice_direct_debit_charged",
            target_type="invoice",
            target_id=invoice.pk,
            target_label=invoice.invoice_number or "",
            changes={"bedrag": str(bedrag)},
        )
    except Exception:  # noqa: BLE001 - loggen mag de afschrijving niet breken
        logger.exception("invoice_direct_debit_log_failed", extra={"invoice_id": invoice.pk})


def _alert_over_limit(invoice: Any, bedrag: Decimal) -> None:
    from alerts.services import AlertService

    AlertService.create(
        tenant=invoice.tenant,
        alert_type="direct_debit_over_limit",
        title=f"Factuur {invoice.invoice_number} is te hoog voor automatische incasso",
        message=(
            f"Het bedrag van EUR {bedrag} ligt boven de grens van EUR {MAX_CHARGE_AMOUNT}. "
            "Er is niets afgeschreven; de klant kan met de gewone betaallink betalen."
        ),
        related_object_type="invoice",
        related_object_id=invoice.pk,
    )


def charge_due_invoices_via_mandate(
    tenant: Tenant,
    today: date,
    *,
    dry_run: bool = False,
) -> ChargeStats:
    """Schrijf alle facturen af die twee dagen geleden zijn gemaild.

    Waarheids-contract: kijkt alleen naar facturen met een ``sent_at`` van
    ``CHARGE_DELAY_DAYS`` dagen of langer geleden die nog niet betaald zijn. Een
    concept-factuur die nooit gemaild is wordt dus nooit afgeschreven: de mail is
    de vooraankondiging. Een fout bij één klant stopt de ronde niet.
    """
    from orders.models import Invoice

    stats = ChargeStats()
    if not getattr(tenant, "direct_debit_enabled", False):
        return stats

    grens = today - timedelta(days=CHARGE_DELAY_DAYS)
    facturen = (
        Invoice.objects.filter(
            tenant=tenant,
            is_paid=False,
            is_credit_note=False,
            sent_at__isnull=False,
            sent_at__date__lte=grens,
        )
        .select_related("tenant")
        .order_by("id")
    )
    for invoice in facturen:
        if dry_run:
            stats.skipped += 1
            continue
        try:
            uitkomst = charge_invoice_via_mandate(invoice)
        except Exception:  # noqa: BLE001 - vangnet: geen enkele klant stopt de ronde
            logger.exception(
                "invoice_direct_debit_unexpected",
                extra={"invoice_id": invoice.pk},
            )
            stats.errors += 1
            continue
        if uitkomst == CHARGE_CHARGED:
            stats.charged += 1
        elif uitkomst == CHARGE_ERROR:
            stats.errors += 1
        else:
            stats.skipped += 1
    return stats


INVOICE_PAID = "paid"
INVOICE_FAILED = "failed"
INVOICE_CHARGED_BACK = "charged_back"
INVOICE_PENDING = "pending"
INVOICE_UNKNOWN = "unknown"


def handle_invoice_payment_status(payment: Any, mollie_payment: Any) -> str:
    """Verwerk de uitkomst van een automatische afschrijving.

    Waarheids-contract:
    - ``paid``: de factuur gaat op betaald via
      ``confirm_invoice_paid_from_mandate`` (zelfde boekhoud-sync als de andere
      betaalwegen). Zijn er chargebacks op het opgehaalde Mollie-object, dan
      gaat de factuur juist terug op open, komt het mandaat op ``charged_back``
      en krijgt de bakker een melding: er is geen geld.
    - ``failed``/``expired``/``cancelled``: de factuur blijft openstaan, het
      mandaat krijgt ``last_failure_at`` en de reden, en bij een echte
      mandaatfout gaat hij op ``revoked``. De bakker krijgt een melding en de
      klant loopt weer in de gewone herinneringsladder.
    - Alles daarbuiten: niets doen (``pending``/``unknown``).

    Idempotent: een tweede webhook over dezelfde betaling verandert niets, want
    de factuur staat dan al op betaald of al op open.
    """
    from orders.services.invoice_payment_confirm import (
        confirm_invoice_paid_from_mandate,
        reopen_invoice_after_chargeback,
    )

    invoice = payment.invoice
    if invoice is None:
        return INVOICE_UNKNOWN

    status = str(getattr(mollie_payment, "status", "") or "")
    if status == "paid":
        if _has_chargeback(mollie_payment):
            reopen_invoice_after_chargeback(invoice)
            _mark_mandate_charged_back(payment, mollie_payment)
            return INVOICE_CHARGED_BACK
        confirm_invoice_paid_from_mandate(invoice, paid_at=timezone.now())
        return INVOICE_PAID

    if status in ("failed", "expired", "canceled", "cancelled"):
        _mark_mandate_failure(payment, mollie_payment)
        return INVOICE_FAILED

    return INVOICE_PENDING


def _has_chargeback(mollie_payment: Any) -> bool:
    """Heeft deze betaling een terugboeking? Leest alleen het opgehaalde object.

    Mollie zet een ``chargebacks``-link op de betaling zodra er een terugboeking
    is; ``has_chargebacks()`` leest precies die link. Niet ``.chargebacks``
    gebruiken: dat is een opvraag-endpoint, geen lijst, en is dus altijd waar.
    Daardoor gold op 6 okt 2026 elke geslaagde incasso als teruggeboekt.
    """
    has_chargebacks = getattr(mollie_payment, "has_chargebacks", None)
    if not callable(has_chargebacks):
        return False
    return bool(has_chargebacks())


def _mandate_for_payment(payment: Any, mollie_payment: Any = None) -> Any:
    """Het mandaat waarmee DEZE betaling is afgeschreven.

    Waarheids-contract, op volgorde:
    1. de vastgelegde FK op de betaling; dat is de waarheid, gezet op het moment
       dat het nog te weten was;
    2. het mandaat-id uit het opgehaalde Mollie-object, voor betalingen van vóór
       die FK;
    3. het lopende geldige mandaat van de klant, als laatste redmiddel.

    Zonder 1 en 2 zou een late webhook van een oude afschrijving een intussen
    vers aangevraagde machtiging intrekken, en moest de klant opnieuw machtigen
    zonder dat er iets nieuws mis was.
    """
    from payments.models import DirectDebitMandate

    if getattr(payment, "direct_debit_mandate_id", None):
        return payment.direct_debit_mandate

    invoice = payment.invoice
    mandate_id = str(getattr(mollie_payment, "mandate_id", "") or "")
    if mandate_id and invoice is not None:
        gebruikt = DirectDebitMandate.objects.filter(
            tenant=invoice.tenant, mollie_mandate_id=mandate_id
        ).first()
        if gebruikt is not None:
            return gebruikt

    customer = _customer_for_invoice(invoice) if invoice is not None else None
    return valid_mandate_for(customer) if customer is not None else None


def _mark_mandate_charged_back(payment: Any, mollie_payment: Any = None) -> None:
    from alerts.services import AlertService
    from payments.models import DirectDebitMandate

    invoice = payment.invoice
    mandate = _mandate_for_payment(payment, mollie_payment)
    if mandate is not None:
        mandate.status = DirectDebitMandate.STATUS_CHARGED_BACK
        mandate.last_failure_at = timezone.now()
        mandate.last_failure_reason = "De klant heeft de afschrijving teruggeboekt."
        mandate.save(
            update_fields=["status", "last_failure_at", "last_failure_reason", "updated_at"]
        )
    AlertService.create(
        tenant=invoice.tenant,
        alert_type="direct_debit_charged_back",
        title=f"Afschrijving teruggeboekt: factuur {invoice.invoice_number}",
        message=(
            "De klant heeft het bedrag teruggeboekt. De factuur staat weer open en de "
            "machtiging is gestopt; neem contact op voor een nieuwe afspraak."
        ),
        related_object_type="invoice",
        related_object_id=invoice.pk,
    )


def _mark_mandate_failure(payment: Any, mollie_payment: Any) -> None:
    """Boek een mislukte afschrijving op het mandaat en meld het de bakker."""
    from alerts.services import AlertService
    from payments.models import DirectDebitMandate

    reden = str(getattr(mollie_payment, "details", "") or "")[:255] or "Afschrijving mislukt."
    invoice = payment.invoice
    mandate = _mandate_for_payment(payment, mollie_payment)
    if mandate is not None:
        mandate.last_failure_at = timezone.now()
        mandate.last_failure_reason = reden
        velden = ["last_failure_at", "last_failure_reason", "updated_at"]
        if _is_mandate_error(mollie_payment):
            # Mollie zegt dat de machtiging zelf niet meer geldig is; dan heeft
            # opnieuw proberen geen zin en moet de klant opnieuw machtigen.
            mandate.status = DirectDebitMandate.STATUS_REVOKED
            velden.append("status")
        mandate.save(update_fields=velden)

    AlertService.create(
        tenant=invoice.tenant,
        alert_type="direct_debit_failed",
        title=f"Incasso mislukt: factuur {invoice.invoice_number}",
        message=(
            "De automatische afschrijving is niet gelukt. De factuur staat open en de klant "
            "krijgt de gewone herinneringen."
        ),
        related_object_type="invoice",
        related_object_id=invoice.pk,
    )


def _is_mandate_error(mollie_payment: Any) -> bool:
    """Wijst de fout op een ongeldige machtiging in plaats van een lege rekening?"""
    code = str(getattr(mollie_payment, "failure_reason", "") or "").lower()
    return "mandate" in code or "invalid_signature" in code


def process_invoice_direct_debit_webhook(
    mollie_payment_id: str, *, tenant: Tenant | None = None
) -> str | None:
    """Verwerk een webhook over een automatische afschrijving, of geef None.

    Waarheids-contract: ``None`` betekent "dit is geen incasso-betaling", zodat
    de aanroeper zijn eigen pad kan lopen. Anders wordt de status ALTIJD opnieuw
    bij Mollie opgehaald (nooit de webhook-body geloven), het ``Payment``
    bijgewerkt en de uitkomst afgehandeld door
    ``handle_invoice_payment_status``.

    Idempotent: een tweede webhook levert dezelfde uitkomst en verandert niets
    meer aan een factuur die al betaald of al heropend is.
    """
    from payments.models import Payment
    from payments.services import MOLLIE_STATUS_MAP, PaymentService

    payment_qs = Payment.objects.filter(
        mollie_payment_id=mollie_payment_id, invoice__isnull=False
    ).select_related("invoice", "invoice__tenant")
    if tenant is not None:
        payment_qs = payment_qs.filter(invoice__tenant=tenant)
    payment = payment_qs.first()
    mollie_payment = None
    resolved_tenant = tenant
    if payment is not None and payment.invoice is not None:
        resolved_tenant = payment.invoice.tenant
    if payment is None and resolved_tenant is not None and mollie_payment_id.startswith("tr_"):
        from payments.services_direct_debit_intent import adopt_lost_direct_debit_response

        try:
            service = PaymentService(tenant=resolved_tenant)
            mollie_payment = service.client.payments.get(mollie_payment_id)
        except Exception:  # noqa: BLE001 - onbekend id kan bij het andere webhookpad horen
            return None
        payment = adopt_lost_direct_debit_response(resolved_tenant, mollie_payment)
    if payment is None or payment.invoice is None:
        return None

    assert payment.invoice is not None
    resolved_tenant = payment.invoice.tenant
    try:
        if mollie_payment is None:
            service = PaymentService(tenant=resolved_tenant)
            mollie_payment = service.client.payments.get(mollie_payment_id)
    except Exception:  # noqa: BLE001 - onbereikbaar Mollie: volgende ronde opnieuw
        logger.warning(
            "invoice_direct_debit_webhook_lookup_failed",
            extra={"mollie_payment_id": mollie_payment_id},
        )
        return INVOICE_UNKNOWN

    nieuwe_status = MOLLIE_STATUS_MAP.get(str(getattr(mollie_payment, "status", "")), "pending")
    if payment.status != nieuwe_status:
        payment.status = nieuwe_status
        if nieuwe_status == "paid":
            payment.paid_at = timezone.now()
        payment.save(update_fields=["status", "paid_at", "updated_at"])

    return handle_invoice_payment_status(payment, mollie_payment)


#: Hoe oud een openstaande incasso-betaling moet zijn voor we hem zelf navragen.
#: Een dag: de webhook is dan echt gemist, en Mollie krijgt geen onnodige calls.
REVERIFY_AFTER_DAYS = 1


def reverify_pending_mandate_payments(tenant: Tenant) -> int:
    """Vraag openstaande incasso-betalingen zelf na bij Mollie.

    Vangnet voor een gemiste webhook: ``check_pending_payments`` kijkt alleen
    naar order-betalingen, dus een afschrijving die blijft hangen zou anders
    eeuwig op ``pending`` staan en de factuur onterecht uit de
    herinneringsladder houden.

    Waarheids-contract: raakt alleen betalingen met een factuur als doel die
    ouder zijn dan ``REVERIFY_AFTER_DAYS`` en nog op ``pending`` staan. Per
    betaling loopt hetzelfde pad als de webhook
    (``process_invoice_direct_debit_webhook``), dus de uitkomst is identiek.
    Geeft het aantal nagevraagde betalingen terug; een fout bij één betaling
    stopt de ronde niet.
    """
    from payments.models import Payment

    grens = timezone.now() - timedelta(days=REVERIFY_AFTER_DAYS)
    payments = Payment.objects.filter(
        invoice__isnull=False,
        invoice__tenant=tenant,
        status="pending",
        created_at__lte=grens,
    ).exclude(mollie_payment_id__isnull=True)

    aantal = 0
    for payment in payments:
        if not payment.mollie_payment_id:
            continue
        try:
            process_invoice_direct_debit_webhook(payment.mollie_payment_id, tenant=tenant)
        except Exception:  # noqa: BLE001 - een klant mag de ronde niet stoppen
            logger.exception(
                "invoice_direct_debit_reverify_failed",
                extra={"payment_id": payment.pk},
            )
            continue
        aantal += 1
    return aantal


@dataclass(frozen=True)
class MandateDisplay:
    """Hoe een machtiging eruitziet in de backoffice."""

    label: str
    badge_class: str
    tooltip: str
    status: str


#: Precies de vijf statussen uit het anker, elk met hun eigen kleur. Één bron voor
#: het overzicht, het klantdetail, de facturenlijst en de support-snapshot: twee
#: labels voor dezelfde staat maakt de bakker onzeker.
_MANDATE_LABELS = {
    "pending": (gettext_noop("Wacht op bevestiging"), "badge--warning"),
    "valid": (gettext_noop("Machtiging actief"), "badge--success"),
    "failed": (gettext_noop("Incasso mislukt"), "badge--danger"),
    "revoked": (gettext_noop("Machtiging ingetrokken"), "badge--danger"),
    "charged_back": (gettext_noop("Teruggeboekt"), "badge--danger"),
}


def mandate_display(customer: Any) -> MandateDisplay | None:
    """Het laatste mandaat van deze klant als label plus badge, of None.

    Waarheids-contract: ``None`` betekent dat deze klant nooit een machtiging
    heeft gehad; de UI toont dan gewoon de betaalwijze van de herhaling. Muteert
    niets. Het laatste mandaat wint, ook als dat een afgesloten mandaat is: dat
    is wat er nu geldt.
    """
    from payments.models import DirectDebitMandate

    mandate = (
        DirectDebitMandate.objects.filter(customer=customer, tenant=customer.tenant)
        # Een gast-machtiging zonder klik is nog niet van deze klant: wie het
        # e-mailadres invulde, bewees de mailbox niet. Pas na activatie telt ze.
        .exclude(status=DirectDebitMandate.STATUS_AWAITING_ACTIVATION)
        # -id als tiebreak: twee mandaten in dezelfde seconde (of dezelfde
        # transactie) hebben hetzelfde created_at, en dan zou de volgorde per
        # database verschillen.
        .order_by("-created_at", "-id").first()
    )
    if mandate is None:
        return None

    # De labels zijn Nederlandse bron (gettext_noop); de weergave volgt de taal van het scherm.
    if mandate.status in _MANDATE_LABELS:
        bron, badge = _MANDATE_LABELS[mandate.status]
        label = _(bron)
    else:
        label, badge = mandate.status, "badge--neutral"
    tooltip = label
    if mandate.status in ("failed", "charged_back") and mandate.last_failure_at:
        datum = timezone.localtime(mandate.last_failure_at).strftime("%d-%m-%Y")
        tooltip = (
            _("Afschrijving van %(datum)s teruggeboekt") % {"datum": datum}
            if mandate.status == "charged_back"
            else _("Afschrijving van %(datum)s mislukt") % {"datum": datum}
        )
    elif mandate.status == "pending" and mandate.invite_sent_at:
        datum = timezone.localtime(mandate.invite_sent_at).strftime("%d-%m-%Y")
        tooltip = _("Bevestigmail verstuurd op %(datum)s") % {"datum": datum}

    return MandateDisplay(label=label, badge_class=badge, tooltip=tooltip, status=mandate.status)
