"""Aanvraag, mailboxbevestiging en expliciete resend zonder publieke adreslookup."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from django.db import transaction
from django.utils import timezone, translation
from django.utils.translation import gettext, gettext_noop

from core.language_policy import normalize_language
from core.models import Tenant
from core.services.activity_log import log_activity
from customers.models import NewsletterConsent
from customers.services.newsletter_consent import confirm_newsletter, request_newsletter
from gifts.models import GiftCampaign, GiftDelivery, GiftGrant
from gifts.services.credentials import load_gift_token, mailbox_context_from_token
from gifts.services.issuance import (
    GiftIssuanceError,
    confirmed_grant_count,
    issue_signup_gift,
    lock_campaign,
    normalize_gift_email,
)
from gifts.services.mail_dispatch import CONFIRM_KEY_PREFIX, schedule_gift_mail
from gifts.services.signup_notice import schedule_signup_notice
from notifications.services.newsletter_latest import schedule_latest_newsletter

#: De toestemmingszin; de vertalingen staan in de catalogus (49T043, besluit productowner 2026-11-18,
#: 1a). Elke taal heeft een eigen versie: wijzig je de zin of een vertaling, verhoog dan de
#: versie van die taal. NL houdt `hlw-gift-v1`, zodat NL-bewijs gelijk blijft.
NEWSLETTER_TEXT = gettext_noop(
    "Ja, ik ontvang graag af en toe berichten van %(bakkerij)s. Afmelden kan in iedere mail."
)
NEWSLETTER_TEXT_VERSIONS = {
    "nl": "hlw-gift-v1",
    "en": "hlw-gift-en-2026-11-18",
    "de": "hlw-gift-de-2026-11-18",
    "fr": "hlw-gift-fr-2026-11-18",
}
NEWSLETTER_TEXT_VERSION = NEWSLETTER_TEXT_VERSIONS["nl"]


def newsletter_text(tenant: Tenant) -> str:
    """Toestemmingszin in de actieve taal, met de naam van de bakkerij."""
    return gettext(NEWSLETTER_TEXT) % {"bakkerij": tenant.name}


def newsletter_text_version() -> str:
    """Versie van de zin zoals hij nu getoond wordt: die van de actieve taal, of NL zonder vertaling."""
    taal = normalize_language(translation.get_language()) or "nl"
    if taal not in NEWSLETTER_TEXT_VERSIONS or gettext(NEWSLETTER_TEXT) == NEWSLETTER_TEXT:
        taal = "nl"
    return NEWSLETTER_TEXT_VERSIONS[taal]


def shown_newsletter_text(tenant: Tenant, version: str) -> tuple[str, str]:
    """Bewijs teruglezen: (taal, zin) die bij `version` hoort; de versie legt de zin vast."""
    taal = next(code for code, versie in NEWSLETTER_TEXT_VERSIONS.items() if versie == version)
    with translation.override(taal):
        return taal, newsletter_text(tenant)


#: Vertaald waar ze naar de browser gaan (`public_response`).
SIGNUP_MESSAGE = gettext_noop(
    "Kijk in je mail en bevestig je aanmelding. Daarna sturen we je cadeaubroodje."
)
# Neutraal: past op de bevestigmail én de cadeaumail, en verraadt niet of het adres bekend is.
RESEND_MESSAGE = gettext_noop(
    "Is dit adres bij ons bekend, dan sturen we de mail opnieuw. "
    "Kijk over een paar minuten in je inbox."
)


class GiftSignupError(ValueError):
    """Bewuste formulierintentie ontbreekt of is ongeldig."""


class GiftCampaignFullError(Exception):
    """De campagne is vol op het moment van bevestigen (B9): geen recht, geen mail."""


@dataclass(frozen=True)
class GiftSignupResult:
    """Private enqueue-instructie; uitsluitend public_response mag naar de browser."""

    grant_id: int | None = None
    mail_kind: str = ""
    delivery_key: str = ""
    message: str = SIGNUP_MESSAGE

    @property
    def public_response(self) -> dict[str, str]:
        return {"message": gettext(self.message)}


def _require_intent(value: bool) -> None:
    if value is not True:
        raise GiftSignupError("Bevestig je keuze om verder te gaan.")


@transaction.atomic
def request_gift_signup(
    tenant: Tenant,
    campaign_id: int,
    email: str,
    *,
    newsletter_requested: bool,
    first_name: str = "",
) -> GiftSignupResult:
    """POST-caller valideert formulier/CSRF; deze service valideert intentie opnieuw.

    De vaste servertekst levert de bewijsversie. Eerste aanvraag geeft één
    bevestigmail (geen code); herhaalde aanvraag niets. De cadeaumail volgt pas na
    bevestigen. Wie al bevestigd of afgemeld is, krijgt meteen de cadeaumail en
    blijft wat hij was. Consent en uitgifte worden samen teruggedraaid bij fouten.
    """
    _require_intent(newsletter_requested)
    if not isinstance(first_name, str) or len(first_name.strip()) > 80:
        raise GiftSignupError("Gebruik een voornaam van maximaal 80 tekens.")
    try:
        grant, created = issue_signup_gift(tenant, campaign_id, email)
    except GiftIssuanceError:
        return GiftSignupResult()
    if grant.expires_at <= timezone.now():
        return GiftSignupResult()
    if created and first_name.strip():
        grant.first_name = first_name.strip()
        grant.save(update_fields=["first_name"])
    consent = request_newsletter(
        tenant, grant.email, source="gift_signup", text_version=newsletter_text_version()
    )
    log_activity(
        tenant=tenant,
        actor=None,
        action="gift_signup_requested",
        target_type="gift_grant",
        target_id=grant.pk,
    )
    # Alleen een pending aanvraag vraagt om bevestiging. Een bestaande lezer of een
    # eerder afgemeld adres krijgt meteen de cadeaumail, zonder statuswijziging.
    kind = "confirm" if consent.status == NewsletterConsent.Status.PENDING else "initial"
    if created and kind == "initial":
        # De mailbox is al bewezen (bestaande lezer): telt meteen tegen de limiet.
        grant.confirmed_at = timezone.now()
        grant.save(update_fields=["confirmed_at"])
    result = GiftSignupResult(grant.pk, grant.source, f"gift:{kind}:{grant.pk}" if created else "")
    schedule_gift_mail(tenant, result)
    if created:
        schedule_signup_notice(tenant, grant)
    return result


@transaction.atomic
def confirm_gift_signup(tenant: Tenant, token: str) -> bool:
    """De klik in de bevestigmail (of de oude bestelknop) bevestigt de aanvraag.

    Caller is uitsluitend de POST die de webshop-JS in een echte browser doet; een
    GET, mailopening of linkscanner komt hier nooit. Het confirm-token bewijst de
    mailbox (alleen die mail bevat het). Pas nu wordt de cadeaumail met code
    gepland (sleutel `gift:initial`, dus nooit dubbel voor wie hem al had). Fail-closed:

    - een ontvanger van een doorgegeven cadeau wordt nooit aangemeld;
    - een eerdere afmelding blijft staan (geen stille herinschrijving);
    - herhaling is idempotent: geen nieuw event, geen tweede mail of recht.

    Geeft True als de aanvraag nu (of al eerder) bevestigd is.
    """
    grant = load_gift_token(tenant, token, purpose="confirm")
    if grant.source != GiftGrant.Source.SIGNUP:
        raise GiftSignupError("Deze link bevestigt geen aanmelding.")
    # Lock-volgorde als bij aanmelden: eerst de campagne, dan de nieuwsbriefrij.
    campaign = lock_campaign(tenant, grant.campaign_id) if grant.confirmed_at is None else None
    status, version = (
        NewsletterConsent.objects.select_for_update()
        .filter(tenant=tenant, email=grant.email)
        .values_list("status", "text_version")
        .first()
    ) or (None, "")
    if status not in (NewsletterConsent.Status.CONFIRMED, NewsletterConsent.Status.PENDING):
        return False
    if campaign is not None:
        _confirm_grant_within_limit(tenant, grant, campaign)
    if status == NewsletterConsent.Status.CONFIRMED:
        return True
    confirm_newsletter(
        tenant,
        mailbox_context_from_token(tenant, token),
        source="gift_mail_click",
        # De klik bevestigt de zin die bij het aanmelden getoond is (taal en versie van toen).
        text_version=(
            version if version in NEWSLETTER_TEXT_VERSIONS.values() else newsletter_text_version()
        ),
    )
    # Overgang: wie de oude cadeaumail al had maar via "opnieuw sturen" een bevestigmail
    # kreeg, is zijn code kwijt; dan na de klik de cadeaumail nog een keer.
    deliveries = GiftDelivery.objects.filter(tenant=tenant, grant=grant)
    again = (
        deliveries.filter(delivery_key=f"gift:initial:{grant.pk}", sent_at__isnull=False).exists()
        and deliveries.filter(delivery_key__startswith=CONFIRM_KEY_PREFIX).exists()
    )
    key = f"gift:resend:{grant.pk}:bevestigd" if again else f"gift:initial:{grant.pk}"
    log_activity(
        tenant=tenant,
        actor=None,
        action="gift_signup_confirmed",
        target_type="gift_grant",
        target_id=grant.pk,
    )
    schedule_gift_mail(tenant, GiftSignupResult(grant.pk, grant.source, key))
    # Daarna, als losse mail, de laatst verstuurde nieuwsbrief (besluit productowner 15 dec 2026, 1a).
    schedule_latest_newsletter(tenant, grant.email)
    return True


def _confirm_grant_within_limit(tenant: Tenant, grant: GiftGrant, campaign: GiftCampaign) -> None:
    """Bevestig het recht onder de (al vastgezette) campagne-lock, of weiger bij vol.

    Alleen bevestigde rechten tellen tegen de limiet, dus pas hier valt het besluit.
    Vol = ``GiftCampaignFullError``: geen recht, geen nieuwsbriefbevestiging, geen
    cadeaumail. De onbevestigde aanmelding ruimt run_cron na 24 uur op.
    """
    if confirmed_grant_count(tenant, campaign) >= campaign.issuance_limit:
        raise GiftCampaignFullError()
    grant.confirmed_at = timezone.now()
    grant.save(update_fields=["confirmed_at"])


@transaction.atomic
def request_gift_resend(
    tenant: Tenant,
    campaign_id: int,
    email: str,
    *,
    resend_requested: bool,
    request_id: UUID,
) -> GiftSignupResult:
    """Expliciete rate-limited POST-caller krijgt uitsluitend een interne mailintentie.

    De request-ID maakt transportretry hetzelfde verzoek. Een eigen aanmelding die
    nog pending is krijgt de bevestigmail opnieuw, anders de cadeaumail. Geen
    heruitgifte, consentwijziging of termijnverlenging; onbekend/verlopen blijft
    publiek neutraal.
    """
    _require_intent(resend_requested)
    if not isinstance(request_id, UUID):
        raise GiftSignupError("Een geldige aanvraagcode is vereist.")
    address = normalize_gift_email(email)
    now = timezone.now()
    grant = GiftGrant.objects.filter(
        tenant=tenant,
        campaign_id=campaign_id,
        email=address,
        issued_at__lte=now,
        expires_at__gt=now,
    ).first()
    if grant is None:
        return GiftSignupResult(message=RESEND_MESSAGE)
    log_activity(
        tenant=tenant,
        actor=None,
        action="gift_resend_requested",
        target_type="gift_grant",
        target_id=grant.pk,
    )
    pending = (
        grant.source == GiftGrant.Source.SIGNUP
        and NewsletterConsent.objects.filter(
            tenant=tenant, email=grant.email, status=NewsletterConsent.Status.PENDING
        ).exists()
    )
    prefix = "gift:confirm-resend" if pending else "gift:resend"
    result = GiftSignupResult(
        grant.pk, grant.source, f"{prefix}:{grant.pk}:{request_id}", message=RESEND_MESSAGE
    )
    schedule_gift_mail(tenant, result)
    return result
