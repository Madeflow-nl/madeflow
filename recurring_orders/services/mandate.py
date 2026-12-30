"""Aanvraag van een incasso-machtiging bij een vaste bestelling.

De bakker kiest "Automatische incasso" bij het aanmaken van een herhaling. Dan
gebeurt hier drie dingen tegelijk: de herhaling ontstaat **inactief** (de cron
en de herstel-commando's filteren op ``is_active=True``, dus er wordt niets
gebakken zolang de klant niet bevestigd heeft), er komt een mandaat op
``pending``, en het moment van uitnodigen wordt vastgelegd zodat de bevestiglink
te maken is.

Elke weigering staat hier als leesbare reden. Diezelfde tekst gebruikt de
serializer aan de buitendeur en straks de uitgeschakelde optie in de modal, zodat
de bakker nooit twee verschillende verhalen krijgt.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext, gettext_noop

from accounts.utils import account_for_customer
from core.logging import get_logger
from customers.models import Customer
from notifications.email_queue.enqueue import enqueue
from payments.models import DirectDebitMandate
from payments.services_direct_debit import open_mandate_for, verify_direct_debit_ready
from recurring_orders.models import OrderSchedule
from recurring_orders.services.create import (
    ScheduleValidationError,
    create_schedule,
    kenmerk_na_betaalwijze,
    wis_kenmerk_bij_rekening,
)
from recurring_orders.services.self_start import (
    REASON_NIETS_TE_BETALEN,
    REASON_NUL_GEEN_INCASSO,
    afspraak_kost_niets,
    bestelling_kost_niets,
    nulpad_voor_afspraak,
    nulpad_voor_bestelling,
)

if TYPE_CHECKING:
    from orders.models import Order

logger = get_logger(__name__)

#: De betaalwijze-code op de herhaling-template.
PAYMENT_METHOD_DIRECT_DEBIT = "direct_debit"

REASON_GATE_OFF = gettext_noop("Automatische incasso staat uit voor deze bakkerij.")
REASON_NO_MOLLIE_KEY = gettext_noop(
    "Koppel eerst een Mollie-account; zonder Mollie is er geen machtiging."
)
REASON_PROFILE_NOT_READY = gettext_noop(
    "Je Mollie-profiel kan nog geen automatische incasso (iDEAL en SEPA-incasso vereist)."
)
REASON_NO_EMAIL = gettext_noop("Klant heeft geen e-mailadres.")
REASON_EMAIL_IN_USE = gettext_noop("E-mailadres is al in gebruik bij een ander account.")
REASON_NO_TEMPLATE = gettext_noop(
    "Deze bestelling kan geen vaste bestelling met incasso worden: kies een bestelling "
    "die wordt afgehaald bij een afhaalpunt."
)


def account_possible_for(customer: Customer, tenant: Any) -> tuple[bool, str]:
    """Kan deze klant een webshop-account krijgen bij deze bakkerij?

    Waarheids-contract: ``(True, "")`` als de klant al een account heeft, of als
    er er een aan te maken is. ``(False, reden)`` als de klant geen e-mailadres
    heeft, of als dat e-mailadres al als gebruikersnaam bestaat terwijl het niet
    het account van deze klant is. Gebruikersnamen zijn platform-breed uniek
    (``accounts/services/__init__.py::create_consumer_account``), dus dat laatste
    is een harde grens en geen detail.

    Muteert niets.
    """
    email = (customer.email or "").strip()
    if not email:
        return False, REASON_NO_EMAIL

    account = account_for_customer(customer)
    if account is not None:
        return True, ""

    if User.objects.filter(username=email).exists():
        return False, REASON_EMAIL_IN_USE

    return True, ""


def direct_debit_tenant_refusal_reason(tenant: Any) -> str | None:
    """Waarom kan deze bakkerij nu géén automatische incasso aanbieden?

    Waarheids-contract (fail-closed): ``None`` betekent dat de drie bakkerijpoorten
    open staan (platform-poort, Mollie-key, Mollie-profiel). Vraagt niets over een
    klant, dus bruikbaar voor een gast zonder klantrecord; die mag de klant-poort
    (``account_possible_for``) nooit als reden te zien krijgen. Muteert niets; raakt
    Mollie hoogstens één keer per uur per bakkerij (gecachet) en de database niet.
    """
    if not getattr(tenant, "direct_debit_enabled", False):
        return REASON_GATE_OFF
    if not (getattr(tenant, "mollie_api_key", "") or ""):
        return REASON_NO_MOLLIE_KEY
    if not verify_direct_debit_ready(tenant):
        return REASON_PROFILE_NOT_READY
    return None


def direct_debit_refusal_reason(tenant: Any, customer: Customer) -> str | None:
    """Waarom kan deze klant nu géén automatische incasso krijgen?

    Waarheids-contract (fail-closed): ``None`` betekent dat alle vijf de poorten
    open staan (platform-poort, Mollie-key, Mollie-profiel, e-mailadres van de
    klant, account mogelijk). Elke andere uitkomst is de leesbare reden, in de
    volgorde waarin de bakker hem kan oplossen. Muteert niets; raakt Mollie
    hoogstens één keer per uur per bakkerij (gecachet).

    Bewust geen bestelling-vraag: of een bestelling van nul euro incasso uitsluit,
    toetst ``request_mandate`` op de bronbestelling (``nulpad_voor_bestelling``).
    """
    tenant_reason = direct_debit_tenant_refusal_reason(tenant)
    if tenant_reason is not None:
        return tenant_reason

    possible, reason = account_possible_for(customer, tenant)
    if not possible:
        return reason
    return None


@transaction.atomic
def request_mandate(
    *,
    tenant: Any,
    customer: Customer,
    template_order: Order,
    frequency: str,
    weekday_mask: list[int],
    interval_days: int | None,
    start_date: date,
    actor: User | None = None,
    created_by_tenant: bool = True,
    language: str = "",
    recorded_language: str = "",
) -> tuple[OrderSchedule, DirectDebitMandate]:
    """Vraag een machtiging aan en zet de vaste bestelling klaar in de wacht.

    Waarheids-contract:
    - De herhaling ontstaat met ``is_active=False`` plus
      ``awaiting_confirmation=True``: hij wacht. Zolang de klant niet bevestigd
      heeft wordt er dus niets gegenereerd; de cron en de herstel-commando's
      filteren allemaal op ``is_active=True``. Het tweede veld is wat een
      wachtende aanvraag onderscheidt van een bewust gestopte herhaling.
    - Bestaat er al een geldige machtiging, dan valt het wachten weg: de
      herhaling gaat meteen lopen en ``awaiting_confirmation`` blijft False
      (``start_mandate_for_schedule`` zet dat).
    - De template krijgt betaalwijze ``direct_debit``; de generator vertaalt dat
      later naar een op-rekening-order.
    - Het mandaat ontstaat op ``pending`` met ``invite_sent_at`` van nu, zodat de
      bevestiglink gemaakt kan worden. Verstuurd wordt er hier nog niets.
    - Fail-closed vangnet: elke weigering uit ``direct_debit_refusal_reason``
      geeft een ``ScheduleValidationError`` met precies die tekst, ook bij een
      aanroep vanuit de shell die de serializer overslaat. Er ontstaat dan geen
      herhaling en geen mandaat (alles in één transactie).
    - Kost de bronbestelling deze klant niets (``nulpad_voor_bestelling``), dan
      ``REASON_NIETS_TE_BETALEN``: een machtiging die nooit bevestigd kan worden
      maken we niet.
    - Loopt er al een machtiging voor deze klant, dan weigert de database die
      tweede (partial unique); dat is de vangnet-laag onder deze functie.
    """
    reason = direct_debit_refusal_reason(tenant, customer)
    if reason is not None:
        raise ScheduleValidationError(reason)
    # Een bestelling van nul euro kan nooit bevestigd worden (mandate_confirm weigert
    # nul); die klant loopt op rekening, zonder machtiging (besluit van de productowner 14 nov 2026).
    if nulpad_voor_bestelling(account_for_customer(customer), template_order):
        raise ScheduleValidationError(gettext(REASON_NIETS_TE_BETALEN))
    # Ook bij bezorgen: een bestelling van nul kan geen eerste betaling krijgen. Een
    # lopende machtiging wordt hergebruikt (start_mandate_for_schedule); die heeft dat
    # niet nodig.
    if open_mandate_for(customer) is None and bestelling_kost_niets(template_order):
        raise ScheduleValidationError(gettext(REASON_NUL_GEEN_INCASSO))

    schedule = create_schedule(
        tenant=tenant,
        customer=customer,
        template_order=template_order,
        frequency=frequency,
        weekday_mask=weekday_mask,
        interval_days=interval_days,
        start_date=start_date,
        created_by_tenant=created_by_tenant,
        # De incasso-poort vervangt hier het rekening-vangnet: er wordt pas
        # gebakken als de eerste bestelling via iDEAL betaald is. Zonder deze
        # vlag zou create_schedule een klant-gestarte aanvraag weigeren omdat
        # allows_on_account nog uit staat, en dat gaat juist pas daarna aan.
        via_mandate=True,
        actor_user=actor,
        language=language,  # COMMIT_56: zie create_schedule
        recorded_language=recorded_language,  # COMMIT_57: vastgelegde checkoutkeuze
    )
    schedule.is_active = False
    schedule.awaiting_confirmation = True
    schedule.save(update_fields=["is_active", "awaiting_confirmation", "updated_at"])

    mandate = start_mandate_for_schedule(schedule, actor=actor)
    return schedule, mandate


@transaction.atomic
def start_mandate_for_schedule(
    schedule: OrderSchedule,
    *,
    actor: User | None = None,
) -> DirectDebitMandate:
    """Zet een BESTAANDE herhaling op incasso en vraag de machtiging aan.

    Waarheids-contract: de template gaat op ``direct_debit``, er komt een mandaat
    op ``pending`` met ``invite_sent_at`` van nu, en de bevestigmail gaat de
    queue in. De herhaling zelf blijft staan zoals hij stond: hij is al actief,
    de klant krijgt gewoon zijn brood, alleen de betaalwijze wisselt zodra de
    machtiging er is. Fail-closed: dezelfde weigeringen als bij een nieuwe
    aanvraag, en zonder ScheduleTemplate gebeurt er niets. Kost de afspraak de
    klant niets (``nulpad_voor_afspraak``), dan ``REASON_NIETS_TE_BETALEN``: dit is
    ook het pad van de bakker (``mandate_switch``).

    Loopt er al een machtiging voor deze klant (``pending`` of ``valid``), dan
    wordt die hergebruikt: één machtiging dekt al zijn vaste bestellingen. Er
    komt dan geen tweede mandaat en geen tweede mail. De partial unique op het
    model blijft het vangnet eronder.
    """
    reason = direct_debit_refusal_reason(schedule.tenant, schedule.customer)
    if reason is not None:
        raise ScheduleValidationError(reason)

    if schedule.template is None:
        raise ScheduleValidationError(REASON_NO_TEMPLATE)
    # Ook vanuit de backoffice (mandate_switch): een afspraak die de klant niets kost,
    # kan nooit een eerste betaling krijgen, dus geen machtiging.
    if nulpad_voor_afspraak(account_for_customer(schedule.customer), schedule):
        raise ScheduleValidationError(gettext(REASON_NIETS_TE_BETALEN))
    # Alleen een nieuwe machtiging heeft een eerste betaling nodig; een lopende wordt
    # hergebruikt en kan best een maand van nul afschrijven.
    if open_mandate_for(schedule.customer) is None and afspraak_kost_niets(schedule):
        raise ScheduleValidationError(gettext(REASON_NUL_GEEN_INCASSO))

    # Eén machtiging per klant dekt al zijn vaste bestellingen. Loopt er al een,
    # dan hoort deze herhaling er gewoon bij: template op incasso, geen tweede
    # mandaat en geen tweede mail. Zonder deze tak liep een tweede herhaling
    # (of een tweede klik op Opslaan) tegen de partial unique aan en dat werd
    # een 500 in plaats van een antwoord.
    bestaand = open_mandate_for(schedule.customer)
    if bestaand is not None:
        schedule.template.payment_method = PAYMENT_METHOD_DIRECT_DEBIT
        schedule.template.save(update_fields=["payment_method"])
        kenmerk_na_betaalwijze(schedule)
        # Is de machtiging al geldig, dan is er niets meer te bevestigen: deze
        # herhaling kan meteen lopen. Zonder deze stap bleef hij eeuwig inactief
        # wachten op een bevestiging die nooit meer komt, want die mail hoort bij
        # het mandaat en dat is er al.
        if bestaand.status == DirectDebitMandate.STATUS_VALID and not schedule.is_active:
            schedule.is_active = True
            # Er valt niets meer te bevestigen, dus er wordt ook niet meer
            # gewacht. Zonder deze regel zou de herhaling tegelijk lopen en
            # wachten, en dat weigert de CheckConstraint op het model.
            schedule.awaiting_confirmation = False
            schedule.save(update_fields=["is_active", "awaiting_confirmation", "updated_at"])
        return bestaand

    schedule.template.payment_method = PAYMENT_METHOD_DIRECT_DEBIT
    schedule.template.save(update_fields=["payment_method"])
    kenmerk_na_betaalwijze(schedule)

    mandate = DirectDebitMandate.objects.create(
        tenant=schedule.tenant,
        customer=schedule.customer,
        schedule=schedule,
        status=DirectDebitMandate.STATUS_PENDING,
        invite_sent_at=timezone.now(),
    )

    log_mandate_activity(mandate, actor, "recurring_mandate_requested")
    send_mandate_invite_mail(mandate)
    return mandate


#: Wat de bakker leest als de database toch een tweede machtiging weigert. Dat
#: kan alleen bij een race tussen twee gelijktijdige verzoeken; de lookup
#: hierboven vangt het normale geval.
REASON_MANDATE_EXISTS = gettext_noop("Er loopt al een machtiging voor deze klant.")


def machtiging_mailcontext(
    mandate: DirectDebitMandate, idempotency_key: str, recipient: str
) -> Any:
    """Context in de taal van de vaste bestelling van de machtiging (COMMIT_78C001).

    Taal van `mandate.schedule`, anders de klantvoorkeur; event-ID is de bestaande
    idempotentiesleutel. `None` bij uitrol uit of fout: dan NL zoals vroeger.
    """
    from notifications.services.communication_context import context_voor_queue

    return context_voor_queue(
        tenant=mandate.tenant,
        event_key=idempotency_key,
        recipient=recipient,
        schedule=mandate.schedule,
        customer=mandate.customer,
    )


def na_commit_machtigingmail(
    mandate: DirectDebitMandate,
    *,
    mail_type: str,
    recipient: str,
    context_ids: dict[str, Any],
    idempotency_key: str,
) -> None:
    """Enqueue een machtigingmail na commit met `machtiging_mailcontext`."""

    def _na_commit() -> None:
        context = machtiging_mailcontext(mandate, idempotency_key, recipient)
        enqueue(
            tenant_id=mandate.tenant_id,
            mail_type=mail_type,
            recipient=recipient,
            context_ids=context_ids,
            idempotency_key=idempotency_key,
            communication_context=context,
        )

    transaction.on_commit(_na_commit)


def send_mandate_invite_mail(mandate: DirectDebitMandate) -> None:
    """Zet de mail "Bevestig je vaste bestelling" in de queue.

    Waarheids-contract: precies één mail per uitnodiging. De idempotency-key
    draagt ``invite_sent_at``, dus een dubbele aanroep binnen dezelfde
    uitnodiging levert geen tweede mail op, en "Mail opnieuw sturen" (dat
    ``invite_sent_at`` verzet) juist wél. Verstuurt pas na commit: een mail met
    een link naar een machtiging die door een rollback nooit bestond, is erger
    dan geen mail. Zonder e-mailadres gebeurt er niets (geen crash); de
    bevestiglink zelf wordt pas op verzendmoment gemaakt, in de renderer.
    """
    email = (mandate.customer.email or "").strip()
    if not email:
        logger.warning("mandate_invite_mail_skipped_no_email", mandate_id=mandate.pk)
        return

    stamp = mandate.invite_sent_at.isoformat() if mandate.invite_sent_at else "0"
    key = f"recurring-mandate-request:{mandate.pk}:{stamp}"
    na_commit_machtigingmail(
        mandate,
        mail_type="recurring_mandate_request",
        recipient=email,
        context_ids={"mandate_id": mandate.pk},
        idempotency_key=key,
    )


def log_mandate_activity(
    mandate: DirectDebitMandate,
    actor: User | None,
    action: str,
) -> None:
    """Registreer een mandaat-mutatie in de audit trail.

    Faalt nooit de mutatie: log-fouten worden geslikt en gelogd, net als bij de
    schedule-mutaties in ``services/create.py``.
    """
    from core.services.activity_log import log_activity

    try:
        log_activity(
            tenant=mandate.tenant,
            actor=actor,
            action=action,
            target_type="direct_debit_mandate",
            target_id=mandate.pk,
            target_label=mandate.customer.name,
        )
    except Exception:
        logger.exception("mandate_activity_log_failed", mandate_id=mandate.pk, action=action)


def ensure_customer_account_for_mandate(mandate: DirectDebitMandate) -> tuple[Any, bool]:
    """Zorg dat de klant een webshop-account heeft dat op rekening mag bestellen.

    Waarheids-contract: geeft ``(account, nieuw)``. Bestond het account al, dan
    worden alleen de drie velden gezet die de incasso nodig heeft
    (``allows_on_account``, ``invoice_frequency="monthly"``,
    ``auto_send_invoice=True``); de rest van het account blijft van de klant.
    Bestond het niet, dan komt er een account met een onbruikbaar wachtwoord:
    de klant kiest er zelf een via de wachtwoord-link, en tot die tijd kan
    niemand ermee inloggen.

    Zonder e-mailadres, of als dat adres al als gebruikersnaam bestaat, gebeurt
    er niets (``(None, False)``); de aanvraag-poort weigert dat geval al.
    """
    # audit: geen gebruikersactie - systeem-stap in de webhook-afhandeling; de
    # gebeurtenis zelf wordt gelogd als recurring_mandate_confirmed door
    # handle_first_payment_paid.
    from accounts.models import CustomerAccount

    account = account_for_customer(mandate.customer)
    if account is not None:
        account.allows_on_account = True
        account.invoice_frequency = "monthly"
        account.auto_send_invoice = True
        if account.next_invoice_date is None:
            account.next_invoice_date = _first_monthly_invoice_date(mandate)
        account.save(
            update_fields=[
                "allows_on_account",
                "invoice_frequency",
                "auto_send_invoice",
                "next_invoice_date",
            ]
        )
        # Nu is er een betaalweg: het kenmerk zonder_betaalweg_bedoeld gaat eraf, net als
        # bij het vinkje van de bakker (save_account_setting).
        wis_kenmerk_bij_rekening(mandate.customer)
        return account, False

    email = (mandate.customer.email or "").strip()
    if not email or User.objects.filter(username=email).exists():
        logger.warning("mandate_account_not_possible", mandate_id=mandate.pk)
        return None, False

    voornaam = (mandate.customer.name or "").split()[0] if mandate.customer.name else ""
    user = User.objects.create_user(username=email, email=email, first_name=voornaam)
    user.set_unusable_password()
    user.save(update_fields=["password"])
    account = CustomerAccount.objects.create(
        user=user,
        customer=mandate.customer,
        tenant=mandate.tenant,
        allows_on_account=True,
        invoice_frequency="monthly",
        auto_send_invoice=True,
        next_invoice_date=_first_monthly_invoice_date(mandate),
    )
    return account, True


def _first_monthly_invoice_date(mandate: DirectDebitMandate) -> date | None:
    """De eerste maandfactuurdatum. Zonder datum pakt generate_invoices het account nooit op.

    ``CustomerAccount.save`` rekent hem alleen uit bij een frequentiewissel op een
    bestaand record, en ook dan valt hij buiten ``update_fields``; daarom hier expliciet.
    """
    from orders.services.invoice_schedule import calculate_next_invoice_date

    return calculate_next_invoice_date("monthly", mandate.tenant.invoice_day_of_week)


def activate_schedule_after_mandate(mandate: DirectDebitMandate) -> OrderSchedule | None:
    """Zet de vaste bestelling aan, vanaf de afhaal ná de eerste bestelling.

    Waarheids-contract: de herhaling wordt actief, wacht niet meer
    (``awaiting_confirmation`` gaat uit) en ``next_run_date`` wijst naar
    de eerstvolgende afhaaldag NA de eerste bestelling. Die eerste bestelling is
    al aangemaakt bij het bevestigen; hem opnieuw genereren zou een dubbele
    bestelling opleveren. Zonder herhaling of zonder eerste bestelling gebeurt
    er niets.
    """
    # audit: geen gebruikersactie - systeem-stap in de webhook-afhandeling; de
    # gebeurtenis zelf wordt gelogd als recurring_mandate_confirmed door
    # handle_first_payment_paid.
    from recurring_orders.schedule_helpers import first_run_after

    schedule = mandate.schedule
    if schedule is None:
        return None

    laatste = schedule.links.order_by("-run_date").values_list("run_date", flat=True).first()
    if laatste is not None:
        try:
            schedule.next_run_date = first_run_after(
                frequency=schedule.frequency,
                weekday_mask=schedule.weekday_mask,
                interval_days=schedule.interval_days,
                from_date=laatste,
                until_date=laatste,
            )
        except ValueError:
            logger.exception("mandate_next_run_date_failed", schedule_id=schedule.pk)

    _zet_herhaling_aan(schedule, extra_velden=["next_run_date"])

    # Eén machtiging dekt alle vaste bestellingen van deze klant. Zette de klant
    # er meer dan een klaar voordat hij bevestigde, dan hangt het mandaat maar
    # aan de eerste; de rest zou blijven liggen zonder ooit nog een moment waarop
    # hij geactiveerd wordt.
    _activeer_meewachtende_herhalingen(mandate, behalve=schedule.pk)
    return schedule


def _zet_herhaling_aan(schedule: OrderSchedule, *, extra_velden: list[str] | None = None) -> bool:
    """Zet een herhaling aan en haal hem uit de wacht. True als dat lukte.

    Waarheids-contract: de partial unique
    (``unique_active_schedule_per_template_per_customer``) kan hier botsen als er
    intussen al een actieve herhaling op dezelfde template-bestelling staat. Die
    botsing wordt opgevangen en gelogd, want deze functie draait in de
    Mollie-webhook: een IntegrityError die doorslaat betekent geen bevestigmail
    en een machtiging waar Mollie wel van weet en wij niet. Het eigen
    savepoint (``atomic``) is nodig omdat de omhullende transactie anders
    onbruikbaar is na de fout.
    """
    velden = ["is_active", "awaiting_confirmation", *(extra_velden or []), "updated_at"]
    schedule.is_active = True
    schedule.awaiting_confirmation = False
    try:
        with transaction.atomic():
            schedule.save(update_fields=velden)
    except IntegrityError:
        logger.warning(
            "mandate_activate_schedule_conflict",
            schedule_id=schedule.pk,
            tenant_id=schedule.tenant_id,
        )
        schedule.refresh_from_db()
        _meld_botsing_aan_de_bakker(schedule)
        return False
    return True


def _meld_botsing_aan_de_bakker(schedule: OrderSchedule) -> None:
    """Zeg tegen de bakker dat deze herhaling niet is aangegaan.

    Waarheids-contract: alleen een melding, geen mutatie. De klant heeft betaald
    en zijn machtiging is geldig, maar deze ene herhaling staat stil en komt daar
    niet vanzelf uit: de opruimtaak kijkt naar openstaande machtigingen, en die
    van hem is juist geldig geworden. Een logregel alleen zou betekenen dat
    niemand het ooit ziet.
    """
    from alerts.services import AlertService

    naam = schedule.customer.name if schedule.customer else "een klant"
    try:
        AlertService.create(
            tenant=schedule.tenant,
            alert_type="recurring_schedule_activation_conflict",
            title=f"Vaste bestelling van {naam} is niet aangegaan",
            message=(
                "De machtiging is geldig en er is betaald, maar deze vaste bestelling "
                "kon niet aangezet worden: er loopt al een herhaling op dezelfde "
                "bestelling. Zet er een stop of pas hem aan, dan loopt het weer."
            ),
            related_object_type="order_schedule",
            related_object_id=schedule.pk,
        )
    except Exception:  # noqa: BLE001 - een melding mag de webhook nooit meenemen
        logger.exception("mandate_activate_conflict_alert_failed", schedule_id=schedule.pk)


def _activeer_meewachtende_herhalingen(mandate: DirectDebitMandate, *, behalve: int) -> None:
    """Zet de andere herhalingen aan die op dezelfde machtiging wachtten.

    Waarheids-contract: raakt alleen herhalingen van dezelfde klant en tenant die
    op bevestiging staan te wachten (``awaiting_confirmation=True``). Een bewust
    gestopte herhaling blijft gestopt: dat onderscheid was er niet toen dit filter
    nog op ``is_active=False`` plus de betaalwijze liep, en daardoor kwam een
    gestopte vaste bestelling vanzelf terug. Actieve herhalingen en andere klanten
    blijven ongemoeid. Muteert de toestand, verder niets: de eerste afhaaldatum
    staat er al op uit het aanmaken.

    Botst er een op de partial unique, dan gaan de andere gewoon door. Eén
    weigerende rij mag de rest niet meenemen en de webhook niet laten vallen.
    """
    # audit: geen gebruikersactie - systeem-stap in dezelfde webhook-afhandeling.
    if mandate.customer_id is None:
        return
    meewachtend = OrderSchedule.objects.filter(
        tenant_id=mandate.tenant_id,
        customer_id=mandate.customer_id,
        awaiting_confirmation=True,
    ).exclude(pk=behalve)
    for andere in meewachtend:
        if not _zet_herhaling_aan(andere):
            continue
        logger.info(
            "mandate_activated_extra_schedule",
            mandate_id=mandate.pk,
            schedule_id=andere.pk,
        )


def send_mandate_confirmed_mail(mandate: DirectDebitMandate, password_url: str = "") -> None:
    """Mail de klant dat zijn vaste bestelling loopt.

    Waarheids-contract: precies één mail per machtiging (idempotency-key op het
    mandaat-id). ``password_url`` hoort erbij als het account net is aangemaakt:
    dat account heeft bewust geen bruikbaar wachtwoord, dus zonder die link kan
    de klant nooit inloggen. Verstuurd na commit; zonder e-mailadres gebeurt er
    niets.
    """
    email = (mandate.customer.email or "").strip()
    if not email:
        logger.warning("mandate_confirmed_mail_skipped_no_email", mandate_id=mandate.pk)
        return

    na_commit_machtigingmail(
        mandate,
        mail_type="recurring_mandate_confirmed",
        recipient=email,
        context_ids={"mandate_id": mandate.pk, "password_url": password_url},
        idempotency_key=f"recurring-mandate-confirmed:{mandate.pk}",
    )


def notify_tenant_mandate_confirmed(mandate: DirectDebitMandate) -> None:
    """Meld de bakker dat een klant zijn vaste bestelling heeft bevestigd.

    Volgt ``tenant.notification_preference``: een melding in de bel bij
    ``inbox``/``both``, een mail bij ``email``/``both``. Geen mutatie van de
    machtiging zelf.
    """
    # audit: geen gebruikersactie - melding aan de bakker; de gebeurtenis zelf
    # wordt gelogd als recurring_mandate_confirmed door handle_first_payment_paid.
    from alerts.services import AlertService

    tenant = mandate.tenant
    voorkeur = getattr(tenant, "notification_preference", "inbox")
    if voorkeur in ("inbox", "both"):
        AlertService.create(
            tenant=tenant,
            alert_type="recurring_mandate_confirmed",
            title=f"{mandate.customer.name} betaalt voortaan automatisch",
            message=(
                "De machtiging staat. De vaste bestelling loopt en het maandbedrag "
                "wordt twee dagen na de factuur afgeschreven."
            ),
            link="/herhalingen/",
            related_object_type="customer",
            related_object_id=mandate.customer_id,
        )
    if voorkeur in ("email", "both"):
        _mail_tenant_mandate_confirmed(mandate)


def _mail_tenant_mandate_confirmed(mandate: DirectDebitMandate) -> None:
    """De bakkersmail bij een bevestigde machtiging (geen queue: klein en direct)."""
    from django.conf import settings

    from branding.models import BrandKit
    from notifications.context._brand import _build_brand_context
    from notifications.services import send_email

    tenant = mandate.tenant
    bakery_email = tenant.notification_email or settings.BAKERY_NOTIFICATION_EMAIL
    if not bakery_email:
        return

    context = _build_brand_context(tenant, BrandKit.load(tenant))
    context.update({"klant_naam": mandate.customer.name})
    from notifications.services.communication_context import context_voor_queue

    send_email(
        template_name="emails/baker_mandate_confirmed.html",
        context=context,
        recipient_email=bakery_email,
        subject=f"Machtiging actief: {mandate.customer.name}",
        tenant=tenant,
        email_type="baker_mandate_confirmed",
        # Gedeelde mailbox van de bakkerij: tenantstandaard (COMMIT_78C001).
        communication_context=context_voor_queue(
            tenant=tenant,
            event_key=f"baker-mandate-confirmed:{mandate.pk}",
            recipient=bakery_email,
        ),
    )
