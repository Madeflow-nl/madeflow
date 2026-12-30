"""De klik in de mail: vaste bestelling van een gast activeren (besluit B5).

Een gast betaalde de eerste bestelling; de machtiging staat op
``awaiting_activation`` en de herhaling inactief klaar. De link in de mail draagt
een eigen token (``guest_activation_token.py``). Wie hem opent
bewijst dat de mailbox van de klant is (R1): pas dan ontstaat het account en gaat de
vaste bestelling aan.

Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.logging import get_logger
from core.services.activity_log import log_activity
from recurring_orders.models import (
    INTENT_STATUS_ACTIVATED,
    INTENT_STATUS_AWAITING_ACTIVATION,
    RecurringCheckoutIntent,
)

if TYPE_CHECKING:
    from accounts.models import CustomerAccount

logger = get_logger(__name__)

RESULT_ACTIVATED = "activated"
RESULT_ON_EXISTING_MANDATE = "on_existing_mandate"
RESULT_ALREADY = "already"
RESULT_EXPIRED = "expired"
RESULT_NOT_ALLOWED = "not_allowed"
RESULT_UNAVAILABLE = "unavailable"


def create_guest_account(
    intent: RecurringCheckoutIntent,
    *,
    first_name: str,
    last_name: str,
    password: str,
) -> CustomerAccount:
    """Maak het account op het bestaande klantrecord van de bestelling.

    Waarheids-contract: via ``create_consumer_account`` (dat ``ValueError`` gooit bij
    een bezet adres of een bestaand account). Het klantrecord zelf wordt niet
    overschreven; alleen de gebruiker krijgt de ingevulde voor- en achternaam. Op
    rekening bestellen (``allows_on_account``) blijft uit. Het wachtwoord is al door
    ``validate_password`` gegaan aan de buitendeur (het Form).
    """
    from accounts.services import create_consumer_account

    account = create_consumer_account(
        customer=intent.customer, password=password, tenant=intent.tenant
    )
    user = account.user
    user.first_name = first_name.strip()[:150]
    user.last_name = last_name.strip()[:150]
    user.save(update_fields=["first_name", "last_name"])
    log_activity(
        tenant=intent.tenant,
        actor=user,
        action="consumer_account_created",
        target_type="customer_account",
        target_id=account.pk,
        target_label=intent.customer.name or user.username,
    )
    return account


def activate_guest_recurring(intent: RecurringCheckoutIntent, account: CustomerAccount) -> str:
    """Zet de vaste bestelling van een gast aan na de klik in de mail.

    Waarheids-contract (fail-closed, één transactie op de gelockte intentie):
    - Alleen een wachtende intentie binnen haar termijn, en alleen voor een actief
      account van precies de klant en bakkerij van de intentie (``not_allowed``).
    - Heeft de klant al een eigen geldige machtiging, dan wordt de nieuwe
      ingetrokken en loopt de herhaling op de bestaande (``on_existing_mandate``).
      Anders wordt de nieuwe machtiging geldig (``activated``).
    - Zonder bruikbare gast-machtiging, of bij een lopende bakkersaanvraag die
      botst, gebeurt er niets (``unavailable``).
    - De herhaling gaat aan met een doorgeschoven startdatum; het account krijgt
      maandelijkse, automatisch verstuurde facturen (nodig voor de incasso), maar
      geen recht om op rekening te bestellen.
    """
    from recurring_orders.services.checkout_intent import activate_checkout_intent

    with transaction.atomic():
        locked = (
            RecurringCheckoutIntent.objects.for_tenant(intent.tenant)
            # Geen select_related op de nullable activated_schedule: in PostgreSQL mag
            # FOR UPDATE niet op de nullable kant van een outer join.
            .select_for_update()
            .select_related("customer", "source_order", "tenant")
            .get(pk=intent.pk)
        )
        refusal = _refusal(locked, account)
        if refusal is not None:
            return refusal
        schedule = locked.activated_schedule
        if schedule is None:
            return RESULT_UNAVAILABLE
        outcome = _activate_mandate_for(locked)
        if outcome == RESULT_UNAVAILABLE:
            return outcome
        _start_schedule(locked, schedule)
        _start_monthly_invoicing(account)
        activate_checkout_intent(locked, schedule)
    log_activity(
        tenant=locked.tenant,
        actor=account.user,
        action="recurring_guest_activated",
        target_type="recurring_checkout_intent",
        target_id=locked.pk,
        target_label=locked.source_order.order_number or str(locked.source_order_id),
    )
    from recurring_orders.services.guest_activation_mail import (
        MAIL_DONE,
        enqueue_guest_activation_mail,
    )

    enqueue_guest_activation_mail(locked, MAIL_DONE)
    return outcome


def _start_schedule(intent: RecurringCheckoutIntent, schedule: Any) -> None:
    """Herhaling aan; een startdatum die intussen voorbij is schuift door.

    Naar de eerste haalbare ritmedag (afhaalpunt open, producten te krijgen), dezelfde
    kern als het afrekenen (`checkout_activation._haalbare_start`, koude blik 5 okt).
    """
    from recurring_orders.services.checkout_activation import (
        GeenHaalbareStartError,
        _effective_start_date,
        _haalbare_start,
    )

    if schedule.next_run_date <= timezone.localdate():
        try:
            start = _haalbare_start(intent)
        except GeenHaalbareStartError:
            # Zeldzaam (product of dag verviel binnen het klikvenster): de afspraak bestaat
            # al, dus niet afwijzen maar loggen; de generator slaat een dag die niet kan over.
            logger.warning("guest_activation_geen_haalbare_start", intent_id=intent.pk)
            start = _effective_start_date(intent)
        schedule.start_date = schedule.next_run_date = start
    schedule.is_active = True
    schedule.awaiting_confirmation = False
    schedule.save(
        update_fields=[
            "is_active",
            "awaiting_confirmation",
            "start_date",
            "next_run_date",
            "updated_at",
        ]
    )


def _start_monthly_invoicing(account: CustomerAccount) -> None:
    """Maandfactuur aan, met een factuurdatum: zonder datum pakt generate_invoices hem nooit op.

    ``CustomerAccount.save`` rekent de datum alleen uit bij een frequentiewissel en valt
    buiten ``update_fields``; daarom hier expliciet. Een al gekozen datum blijft staan.
    """
    from orders.services.invoice_schedule import calculate_next_invoice_date

    account.invoice_frequency = "monthly"
    account.auto_send_invoice = True
    if account.next_invoice_date is None:
        account.next_invoice_date = calculate_next_invoice_date(
            "monthly", account.tenant.invoice_day_of_week
        )
    account.save(update_fields=["invoice_frequency", "auto_send_invoice", "next_invoice_date"])


def _refusal(intent: RecurringCheckoutIntent, account: CustomerAccount) -> str | None:
    if intent.status == INTENT_STATUS_ACTIVATED:
        return RESULT_ALREADY
    if intent.status != INTENT_STATUS_AWAITING_ACTIVATION or not intent.requires_activation:
        return RESULT_EXPIRED
    if intent.activation_expires_at is None or timezone.now() >= intent.activation_expires_at:
        return RESULT_EXPIRED
    if (
        not account.is_active
        or account.tenant_id != intent.tenant_id
        or account.customer_id != intent.customer_id
    ):
        logger.warning("guest_activation_wrong_account", intent_id=intent.pk, account_id=account.pk)
        return RESULT_NOT_ALLOWED
    return None


def _activate_mandate_for(intent: RecurringCheckoutIntent) -> str:
    """Maak de gast-machtiging geldig, of trek hem in als de klant er al een heeft."""
    from payments.models import DirectDebitMandate
    from payments.services_direct_debit import valid_mandate_for
    from payments.services_direct_debit_revoke import mandate_for_intent, revoke_activation_mandate

    gast = mandate_for_intent(intent)
    eigen = valid_mandate_for(intent.customer)
    if eigen is not None and (gast is None or eigen.pk != gast.pk):
        if gast is not None and gast.status == DirectDebitMandate.STATUS_AWAITING_ACTIVATION:
            revoke_activation_mandate(gast, reason="Klant had al een geldige machtiging.")
        return RESULT_ON_EXISTING_MANDATE
    if (
        gast is None
        or gast.status != DirectDebitMandate.STATUS_AWAITING_ACTIVATION
        or not gast.mollie_mandate_id
    ):
        logger.warning("guest_activation_mandate_unavailable", intent_id=intent.pk)
        return RESULT_UNAVAILABLE
    gast.status = DirectDebitMandate.STATUS_VALID
    gast.confirmed_at = timezone.now()
    gast.schedule = intent.activated_schedule
    try:
        with transaction.atomic():
            gast.save(update_fields=["status", "confirmed_at", "schedule", "updated_at"])
    except IntegrityError:
        # Een lopende bakkersaanvraag (pending) van deze klant: niet stil overschrijven.
        logger.warning("guest_activation_open_mandate_conflict", intent_id=intent.pk)
        return RESULT_UNAVAILABLE
    return RESULT_ACTIVATED


def activate_new_guest(
    intent: RecurringCheckoutIntent,
    *,
    first_name: str,
    last_name: str,
    password: str,
) -> tuple[str, CustomerAccount | None]:
    """Account aanmaken en de vaste bestelling aanzetten, als één geheel.

    Waarheids-contract: alles of niets. Lukt het account niet (adres bezet, er is al
    een account) of zegt de activatie iets anders dan ``activated`` of
    ``on_existing_mandate``, dan rolt ook het account terug en is het tweede element
    ``None``. Een Mollie-intrekking die al gebeurde blijft gebeurd; lokaal volgt die
    dan bij een volgende poging of de cron.
    """
    with transaction.atomic():
        try:
            account = create_guest_account(
                intent, first_name=first_name, last_name=last_name, password=password
            )
        except ValueError:
            transaction.set_rollback(True)
            return RESULT_UNAVAILABLE, None
        outcome = activate_guest_recurring(intent, account)
        if outcome not in (RESULT_ACTIVATED, RESULT_ON_EXISTING_MANDATE):
            transaction.set_rollback(True)
            return outcome, None
    return outcome, account


ROUTE_NEW_ACCOUNT = "new_account"
ROUTE_EXISTING_ACCOUNT = "existing_account"
ROUTE_ADDRESS_ELSEWHERE = "address_elsewhere"

REASON_ADDRESS_ELSEWHERE = "E-mailadres hoort al bij een account buiten dit klantrecord."


def activation_route(intent: RecurringCheckoutIntent) -> str:
    """Welke weg de klik neemt: nieuw account, inloggen, of kan niet.

    Waarheids-contract: ``existing_account`` als het klantrecord van de intentie al
    een account in deze bakkerij heeft (dan eerst inloggen als die klant).
    ``address_elsewhere`` als het e-mailadres ontbreekt of al als gebruikersnaam
    bestaat zonder account op dit klantrecord: gebruikersnamen zijn platformbreed
    uniek, dus een account op dit record kan dan nooit ontstaan. Anders
    ``new_account``. Muteert niets.
    """
    from django.contrib.auth.models import User

    from accounts.utils import account_for_customer

    account = account_for_customer(intent.customer)
    if account is not None and account.tenant_id == intent.tenant_id:
        return ROUTE_EXISTING_ACCOUNT
    email = (intent.customer.email or "").strip()
    if account is not None or not email or User.objects.filter(username__iexact=email).exists():
        return ROUTE_ADDRESS_ELSEWHERE
    return ROUTE_NEW_ACCOUNT


def refuse_address_elsewhere(intent: RecurringCheckoutIntent) -> str:
    """Activeren kan nooit: trek de machtiging meteen in en laat de wens vervallen.

    Waarheids-contract: alleen als ``activation_route`` echt ``address_elsewhere``
    zegt (anders ``refused``, en er gebeurt niets). Loopt verder via
    ``close_guest_activation``: eerst Mollie, dan pas ``expired``; bij een Mollie-fout
    blijft de wens wachten en ruimt de cron hem later op.
    """
    from payments.services_direct_debit_revoke import REVOKE_REFUSED, close_guest_activation

    if activation_route(intent) != ROUTE_ADDRESS_ELSEWHERE:
        return REVOKE_REFUSED
    # audit: geen gebruikersactie - close_guest_activation logt de intrekking op de machtiging.
    outcome = close_guest_activation(intent, reason=REASON_ADDRESS_ELSEWHERE)
    logger.info("guest_activation_address_elsewhere", intent_id=intent.pk, outcome=outcome)
    return outcome
