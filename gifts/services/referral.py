"""Een gecontroleerde gever kan één nieuwe ontvanger blij maken."""

from __future__ import annotations

from collections.abc import Iterable

from django.conf import settings
from django.db import transaction
from django.utils.crypto import salted_hmac

from core.models import Tenant
from core.services.activity_log import log_activity
from customers.models import NewsletterConsent
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.credentials import load_gift_token
from gifts.services.issuance import (
    ISSUANCE_REASONS,
    GiftIssuanceError,
    _issue_new_grant,
    lock_campaign,
    normalize_gift_email,
)
from gifts.services.mail_dispatch import schedule_gift_mail
from gifts.services.signup import GiftSignupResult
from notifications.services.provider import active_provider

# Interne redencodes van een mislukte doorgave, voor het spoor bij een klacht. Nooit klanttekst:
# de klant ziet altijd dezelfde zin. Onbekende code = "onbekend" (fail-closed vangnet).
SHARE_FAILURE_REASONS = ISSUANCE_REASONS | frozenset(
    {
        "geen_vrijgave",
        "niet_bevestigd",
        "naam_ongeldig",
        "al_doorgegeven_ander_adres",
        "ontvanger_heeft_cadeau",
        "ontvanger_afgemeld",
        "invoer_ongeldig",
    }
)


class GiftReferralError(ValueError):
    def __init__(self, reason: str = "onbekend") -> None:
        super().__init__("Dit cadeau kan nu niet worden doorgegeven.")
        self.reason = reason if reason in SHARE_FAILURE_REASONS else "onbekend"


def _approved_route(tenant: Tenant, campaign: GiftCampaign, setting_name: str) -> dict[str, str]:
    """Vertrouwde releaseconfig, nooit browserinput; ontbrekend betekent gesloten.

    Een referentie is een verwijzing naar de vereiste inhoudelijke toets, geen
    automatisch juridisch oordeel. Alleen de expliciet gebonden Postmark-route
    is voorbereid; verzendservice moet vlak voor verzending opnieuw controleren.
    """
    routes = getattr(settings, setting_name, {})
    route = routes.get(f"{tenant.pk}:{campaign.pk}") if isinstance(routes, dict) else None
    keys = ("approval_reference", "provider", "sender_domain", "stream", "classification")
    if not isinstance(route, dict) or any(
        not isinstance(route.get(key), str) or not route[key].strip() for key in keys
    ):
        raise GiftReferralError("geen_vrijgave")
    if (
        campaign.tenant_id != tenant.pk
        or route["provider"] != "postmark"
        or not tenant.email_provider
        or active_provider(tenant) != route["provider"]
        or tenant.sender_domain != route["sender_domain"]
        or not getattr(settings, "POSTMARK_SERVER_TOKEN", "")
        or route["classification"] not in {"broadcast", "transactional"}
        or (route["classification"] == "transactional") != (route["stream"] == "outbound")
    ):
        raise GiftReferralError("geen_vrijgave")
    result = {key: route[key] for key in keys}
    if route["classification"] == "broadcast":
        server_id = str(route.get("server_id", ""))
        if not server_id.isdigit() or int(server_id) <= 0:
            raise GiftReferralError("geen_vrijgave")
        result["server_id"] = server_id
    return result


def referral_route(tenant: Tenant, campaign: GiftCampaign) -> dict[str, str]:
    return _approved_route(tenant, campaign, "GIFT_REFERRAL_ROUTES")


def share_block_route(tenant: Tenant, campaign: GiftCampaign) -> dict[str, str]:
    """Losse vrijgave voor het wervende rijzen-blok, geen afgeleide toestemming."""
    referral = referral_route(tenant, campaign)
    block = _approved_route(tenant, campaign, "GIFT_SHARE_BLOCK_ROUTES")
    if any(
        block[key] != referral[key]
        for key in ("provider", "sender_domain", "stream", "classification")
    ):
        raise GiftReferralError("geen_vrijgave")
    return block


@transaction.atomic
def give_gift(
    tenant: Tenant,
    token: str,
    email: str,
    *,
    giver_name: str,
    first_name: str,
    send_requested: bool,
) -> GiftSignupResult:
    """Expliciete POST-caller; controleer capability en intentie ook bij directe call.

    Lockvolgorde campagne, daarna gever. Dezelfde ontvanger is dezelfde doorgave,
    ongeacht transportretry. Resultaat is privé, bevat nooit de ontvangercode.
    """
    if send_requested is not True:
        raise GiftReferralError("niet_bevestigd")
    if any(
        not isinstance(name, str) or not name.strip() or len(name.strip()) > 80
        for name in (giver_name, first_name)
    ):
        raise GiftReferralError("naam_ongeldig")
    verified = load_gift_token(tenant, token, purpose="share")
    address = normalize_gift_email(email)
    campaign = lock_campaign(tenant, verified.campaign_id)
    giver = GiftGrant.objects.select_for_update().get(tenant=tenant, pk=verified.pk)
    load_gift_token(tenant, token, purpose="share")  # verval opnieuw na wachten op de lock
    referral_route(tenant, campaign)
    existing = GiftGrant.objects.filter(tenant=tenant, referred_by=giver).first()
    if existing is not None:
        if existing.email != address:
            raise GiftReferralError("al_doorgegeven_ander_adres")
        result = GiftSignupResult(existing.pk, existing.source, f"gift:initial:{existing.pk}")
        schedule_gift_mail(tenant, result)
        return result
    if GiftGrant.objects.filter(tenant=tenant, campaign=campaign, email=address).exists():
        raise GiftReferralError("ontvanger_heeft_cadeau")
    if NewsletterConsent.objects.filter(
        tenant=tenant, email=address, status=NewsletterConsent.Status.UNSUBSCRIBED
    ).exists():
        raise GiftReferralError("ontvanger_afgemeld")
    recipient = _issue_new_grant(
        tenant,
        campaign,
        address,
        referred_by=giver,
        first_name=first_name.strip(),
        giver_name=giver_name.strip(),
        confirmed=True,
    )
    log_activity(
        tenant=tenant,
        actor=None,
        action="gift_shared",
        target_type="gift_grant",
        target_id=giver.pk,
        changes={"recipient_grant_id": recipient.pk},
    )
    result = GiftSignupResult(recipient.pk, recipient.source, f"gift:initial:{recipient.pk}")
    schedule_gift_mail(tenant, result)
    return result


SHARE_TRAIL_ACTIONS = {"preview": "gift_share_preview", "failed": "gift_share_failed"}
SHARE_FORM_FIELDS = frozenset(
    {"token", "email", "giver_name", "first_name", "send_requested", "non_field_errors"}
)


def recipient_fingerprint(email: str) -> str:
    """Vaste afleiding van een ontvangeradres; leeg bij een ongeldig adres.

    Hiermee is een door de klant genoemd adres achteraf te toetsen, zonder dat het
    adres zelf ergens wordt bewaard.
    """
    try:
        address = normalize_gift_email(email)
    except GiftIssuanceError:
        return ""
    return salted_hmac("gift-share-recipient-v1", address, algorithm="sha256").hexdigest()


def record_share_attempt(
    tenant: Tenant,
    giver: GiftGrant,
    *,
    outcome: str,
    reason: str = "",
    recipient_email: str = "",
    fields: Iterable[str] = (),
) -> None:
    """Leg een doorgeefpoging vast voor het uitzoeken van een klacht.

    Contract: roep aan na ``give_gift`` (buiten zijn transactie), anders rolt de regel
    bij een mislukking mee terug. ``outcome`` is ``preview`` of ``failed``; een gelukte
    doorgave logt ``give_gift`` zelf als ``gift_shared``. Fail-closed: een reden buiten
    ``SHARE_FAILURE_REASONS`` wordt ``onbekend``, alleen bekende veldnamen en nooit het
    leesbare adres. Een gever van een andere tenant of een onbekende uitkomst is een
    programmeerfout (ValueError).
    """
    action = SHARE_TRAIL_ACTIONS.get(outcome)
    if action is None or giver.tenant_id != tenant.pk:
        raise ValueError("Ongeldige doorgeefpoging voor het spoor.")
    changes: dict[str, object] = {}
    if outcome == "failed":
        changes["reason"] = reason if reason in SHARE_FAILURE_REASONS else "onbekend"
    fingerprint = recipient_fingerprint(recipient_email) if recipient_email else ""
    if fingerprint:
        changes["ontvanger"] = fingerprint
    known = sorted(field for field in set(fields) if field in SHARE_FORM_FIELDS)
    if known:
        changes["velden"] = known
    log_activity(
        tenant=tenant,
        actor=None,
        action=action,
        target_type="gift_grant",
        target_id=giver.pk,
        changes=changes,
    )
