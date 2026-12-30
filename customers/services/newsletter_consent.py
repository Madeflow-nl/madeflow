"""Centrale nieuwsbriefstatus; een adres of een klantvlag is geen mailboxbewijs."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime

from django.core import signing
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from core.models import Tenant
from core.services.activity_log import log_activity
from customers.models import Customer, NewsletterConsent, NewsletterConsentEvent

MAILBOX_PROOF_SALT = "newsletter-internal-mailbox-v1"
MAILBOX_PROOF_MAX_AGE = 60


class NewsletterConsentError(ValueError):
    """De gevraagde keuze is niet toegestaan met deze invoer of dit bewijs."""


@dataclass(frozen=True)
class MailboxContext:
    """Kortlevend intern bewijs, uitsluitend uitgegeven na capability-verificatie.

    Geen publieke issuer in deze module. Een latere geverifieerde token-/provider-
    adapter ondertekent scope, tenant en de mailbox uit de gecontroleerde bron.
    Confirm- en unsubscribe-bevoegdheid hebben afzonderlijke salts en scopes.
    """

    proof: str = field(repr=False)


def _normalize_email(email: object) -> str:
    if not isinstance(email, str):
        raise NewsletterConsentError("Een geldig e-mailadres is vereist.")
    address = email.strip().lower()
    try:
        validate_email(address)
    except ValidationError:
        raise NewsletterConsentError("Een geldig e-mailadres is vereist.") from None
    return address


def _mailbox(context: MailboxContext, tenant: Tenant, action: str) -> str:
    if not isinstance(context, MailboxContext) or not isinstance(context.proof, str):
        raise NewsletterConsentError("Gecontroleerd mailboxbewijs is vereist.")
    try:
        data = signing.loads(
            context.proof, salt=f"{MAILBOX_PROOF_SALT}.{action}", max_age=MAILBOX_PROOF_MAX_AGE
        )
    except (signing.BadSignature, ValueError, TypeError):
        raise NewsletterConsentError("Ongeldig of verlopen mailboxbewijs.") from None
    if (
        not isinstance(data, dict)
        or data.get("scope") != f"newsletter-{action}"
        or type(data.get("tenant")) is not int
        or data["tenant"] != tenant.pk
    ):
        raise NewsletterConsentError("Ongeldig of verlopen mailboxbewijs.")
    return _normalize_email(data.get("email"))


def _lock_consent(tenant: Tenant, email: str) -> tuple[NewsletterConsent, bool]:
    qs = NewsletterConsent.objects.select_for_update().filter(tenant=tenant)
    try:
        # Save valideert uniqueness vóór INSERT. Een gelijktijdige eerste aanvraag
        # kan daardoor zowel ValidationError als de door get_or_create afgehandelde
        # IntegrityError opleveren. Na rollback locken we dezelfde bestaande rij.
        with transaction.atomic():
            return qs.get_or_create(tenant=tenant, email=email)
    except ValidationError as exc:
        try:
            return qs.get(email=email), False
        except NewsletterConsent.DoesNotExist:
            raise exc from None


def _record_change(tenant: Tenant, consent: NewsletterConsent, old_status: str | None) -> None:
    consent.save()
    NewsletterConsentEvent.objects.create(
        tenant=tenant,
        consent=consent,
        status=consent.status,
        source=consent.source,
        text_version=consent.text_version,
    )
    log_activity(
        tenant=tenant,
        actor=None,
        action=f"newsletter_{consent.status}",
        target_type="newsletter_consent",
        target_id=consent.pk,
        changes={"status": {"old": old_status, "new": consent.status}},
    )


def _require_copy(source: str, text_version: str | None = None) -> None:
    values = (source,) if text_version is None else (source, text_version)
    if any(not isinstance(value, str) or not value.strip() for value in values):
        raise NewsletterConsentError("Bron en toestemmingstekst moeten vastliggen.")


@transaction.atomic
def request_newsletter(
    tenant: Tenant, email: str, *, source: str, text_version: str
) -> NewsletterConsent:
    """Signup vraagt pending aan; heraanvragen bevestigt of heractiveert nooit.

    Status, historie en audit vallen in één transactie. De HTTP-/signupcaller
    vertaalt validatiefouten; geen mail, account of cadeau in deze service.
    """
    _require_copy(source, text_version)
    consent, created = _lock_consent(tenant, _normalize_email(email))
    if created:
        consent.source, consent.text_version = source, text_version
        consent.requested_at = timezone.now()
        _record_change(tenant, consent, None)
    return consent


@transaction.atomic
def confirm_newsletter(
    tenant: Tenant,
    context: MailboxContext,
    *,
    source: str,
    text_version: str,
    explicit_resubscribe: bool = False,
) -> NewsletterConsent:
    """Bewuste opt-in na mailboxverificatie; caller mag dit nooit vanuit GET aanroepen.

    Controleert het echte interne bewijs opnieuw; schrijft onder rijlock en eigen
    transactie. Ook geldig voor cadeauontvangers zonder eerdere pending aanvraag.
    """
    email = _mailbox(context, tenant, "confirm")
    _require_copy(source, text_version)
    consent, created = _lock_consent(tenant, email)
    if consent.status == NewsletterConsent.Status.CONFIRMED:
        return consent
    if consent.status == NewsletterConsent.Status.UNSUBSCRIBED and explicit_resubscribe is not True:
        raise NewsletterConsentError("Opnieuw inschrijven vraagt een bewuste bevestiging.")
    old_status = None if created else consent.status
    consent.status = NewsletterConsent.Status.CONFIRMED
    consent.source, consent.text_version = source, text_version
    consent.requested_at = consent.requested_at or timezone.now()
    consent.confirmed_at, consent.unsubscribed_at = timezone.now(), None
    _record_change(tenant, consent, old_status)
    return consent


@transaction.atomic
def unsubscribe_newsletter(
    tenant: Tenant, context: MailboxContext, *, source: str
) -> NewsletterConsent:
    """Gecontroleerde afmelding zonder Customer; een provideradapter bewijst de scope.

    Eigen transactie omvat status, historie en audit. Behoudt cadeau, overige klantvoorkeuren
    en eerder consentbewijs; caller handelt verificatie-/opslagfouten af.
    """
    email = _mailbox(context, tenant, "unsubscribe")
    _require_copy(source)
    consent, created = _lock_consent(tenant, email)
    if consent.status != NewsletterConsent.Status.UNSUBSCRIBED:
        old_status = None if created else consent.status
        consent.status = NewsletterConsent.Status.UNSUBSCRIBED
        consent.source, consent.unsubscribed_at = source, timezone.now()
        _record_change(tenant, consent, old_status)
    optouts = Customer.objects.filter(
        tenant=tenant, email__iexact=email, monthly_update_enabled=True
    ).update(monthly_update_enabled=False)
    if optouts:
        log_activity(
            tenant=tenant,
            actor=None,
            action="newsletter_customer_optout",
            target_type="newsletter_consent",
            target_id=consent.pk,
            changes={"monthly_update_enabled": {"old": True, "new": False}, "customers": optouts},
        )
    return consent


LEGACY_SIGNUP_SOURCE = "gift_signup"


@transaction.atomic
def confirm_legacy_pending(
    tenant: Tenant,
    emails: Collection[str],
    requested_before: datetime,
    *,
    source: str,
    text_version: str,
    apply: bool = False,
) -> list[NewsletterConsent]:
    """Eenmalig: pending cadeauaanvragen van vóór de bevestigmail op bevestigd zetten.

    De caller levert de adressen die hun oude cadeaumail echt kregen (de gifts-app weet
    dat); daarbinnen alleen status pending, bron `gift_signup` en aangevraagd vóór het
    moment. Bevestigde en afgemelde adressen en andere tenants blijven ongemoeid. Zonder
    mailboxbewijs: bewust, besluit 30 sep 2026 (hij neemt het risico), met eigen
    bron en tekstversie zodat het altijd herkenbaar blijft. Geen mail. Zonder `apply`
    alleen de lijst (dry-run). Per adres historie en audit via `_record_change`.
    """
    _require_copy(source, text_version)
    if timezone.is_naive(requested_before):
        raise NewsletterConsentError("Het moment moet een tijdzone hebben.")
    consents = (
        NewsletterConsent.objects.select_for_update()
        .filter(
            tenant=tenant,
            status=NewsletterConsent.Status.PENDING,
            source=LEGACY_SIGNUP_SOURCE,
            requested_at__lt=requested_before,
            email__in=list(emails),
        )
        .order_by("pk")
    )
    selected = list(consents)
    for consent in selected:
        if apply:
            consent.status = NewsletterConsent.Status.CONFIRMED
            consent.source, consent.text_version = source, text_version
            consent.confirmed_at = timezone.now()
            _record_change(tenant, consent, NewsletterConsent.Status.PENDING)
    return selected
