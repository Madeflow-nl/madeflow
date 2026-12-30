"""Een cadeaucode is een prijsrecht, een scoped mailtoken geeft persoonlijke toegang."""

from __future__ import annotations

import hashlib
import secrets

from django.core import signing
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.models import Tenant
from core.services.legacy_signing import loads_met_oude_sleutels
from customers.services.newsletter_consent import MAILBOX_PROOF_SALT, MailboxContext
from gifts.models import GiftGrant

GIFT_TOKEN_MAX_AGE = 90 * 24 * 60 * 60
GIFT_TOKEN_SALT = "hlw-gift-mail-v1"
_PURPOSES = frozenset({"confirm", "share", "checkout"})
# Geen 0/O, 1/I/L: de code wordt overgetypt uit een mail of van papier.
CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_LENGTH = 8
_CODE_ATTEMPTS = 5


class InvalidGiftCredential(ValueError):
    def __init__(self) -> None:
        super().__init__("Het cadeau is ongeldig of verlopen.")


def _tenant_prefix(tenant: Tenant) -> str:
    return (tenant.order_prefix or "").strip().upper()


def _normalized_code(tenant: Tenant, code: str) -> str:
    """Handmatige invoer naar de 8 codetekens; fail-closed bij alles daarbuiten.

    Hoofd-/kleine letters, spaties en streepjes tellen niet. Het bestelvoorvoegsel
    van déze tenant mag ervoor staan en valt weg, zodat opmaak de lookup niet raakt.
    """
    if not isinstance(code, str):
        raise InvalidGiftCredential()
    normalized = "".join(code.split()).replace("-", "").upper()
    prefix = _tenant_prefix(tenant)
    if prefix and len(normalized) == len(prefix) + CODE_LENGTH and normalized.startswith(prefix):
        normalized = normalized[len(prefix) :]
    if len(normalized) != CODE_LENGTH or any(char not in CODE_ALPHABET for char in normalized):
        raise InvalidGiftCredential()
    return normalized


def _digest(tenant: Tenant, code: str) -> str:
    return hashlib.sha256(f"{tenant.pk}:{_normalized_code(tenant, code)}".encode()).hexdigest()


def _new_code() -> str:
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    return f"{raw[:4]}-{raw[4:]}"


def display_code(tenant: Tenant, code: str) -> str:
    """Weergave voor mail en pagina: ``<PREFIX>-XXXX-XXXX``, zonder prefix ``XXXX-XXXX``.

    Read-only, zonder opslag. Het voorvoegsel komt altijd van de huidige tenant.
    """
    normalized = _normalized_code(tenant, code)
    body = f"{normalized[:4]}-{normalized[4:]}"
    prefix = _tenant_prefix(tenant)
    return f"{prefix}-{body}" if prefix else body


def _grant(tenant: Tenant, grant_id: int, *, lock: bool = False) -> GiftGrant:
    if type(grant_id) is not int:
        raise InvalidGiftCredential()
    now = timezone.now()
    qs = GiftGrant.objects.filter(
        tenant=tenant, pk=grant_id, issued_at__lte=now, expires_at__gt=now
    )
    if lock:
        qs = qs.select_for_update()
    grant: GiftGrant | None = qs.first()
    if grant is None:
        raise InvalidGiftCredential()
    return grant


def _check_purpose(purpose: str) -> None:
    if not isinstance(purpose, str) or purpose not in _PURPOSES:
        raise InvalidGiftCredential()


@transaction.atomic
def ensure_code(tenant: Tenant, grant_id: int) -> str:
    """Uitgifte/resend gebruikt één code bij een reeds uitgegeven recht.

    Eigen transactie en rijlock; geen verlenging of extra recht. Een botsing met
    een bestaande code van deze tenant trekt opnieuw, begrensd tot vijf pogingen.
    De caller vangt opslag-/credentialfouten af en mag de code nooit loggen.
    """
    # audit: geen gebruikersactie - credentialopslag; de uitgifteservice logt de deelname.
    grant = _grant(tenant, grant_id, lock=True)
    if grant.code:
        if not secrets.compare_digest(grant.code_digest, _digest(tenant, grant.code)):
            raise InvalidGiftCredential()
        return grant.code
    for _attempt in range(_CODE_ATTEMPTS):
        code = _new_code()
        digest = _digest(tenant, code)
        if GiftGrant.objects.filter(tenant=tenant, code_digest=digest).exists():
            continue
        grant.code, grant.code_digest = code, digest
        try:
            with transaction.atomic():
                grant.save(update_fields=["code", "code_digest"])
        except IntegrityError:
            # Race op de unieke (tenant, code_digest): nieuwe code trekken.
            grant.code = grant.code_digest = ""
            continue
        return grant.code
    raise InvalidGiftCredential()


def lookup_code(tenant: Tenant, code: str) -> GiftGrant | None:
    """Read-only prijsrechtlookup voor quote/verzilveren, nooit persoonlijke toegang.

    Deze interne modeluitkomst mag niet als publiek order-/klantobject worden
    geserialiseerd. Verzilveren moet het recht later onder lock opnieuw toetsen.
    """
    try:
        digest = _digest(tenant, code)
    except InvalidGiftCredential:
        return None
    now = timezone.now()
    return (
        GiftGrant.objects.filter(
            tenant=tenant, code_digest=digest, issued_at__lte=now, expires_at__gt=now
        )
        .select_related("campaign", "product")
        .first()
    )


def make_gift_token(tenant: Tenant, grant_id: int, *, purpose: str) -> str:
    """Mailrenderer maakt een doelgebonden link voor de ontvanger van dit recht.

    Read-only; geen publieke issuer-endpoint. Geen ruwe code of mailbox in het
    token. Zowel max_age als de vaste vervaldatum begrenzen latere verificatie.
    """
    _check_purpose(purpose)
    grant = _grant(tenant, grant_id)
    return signing.dumps(
        {"scope": f"gift-{purpose}", "tenant": tenant.pk, "grant": grant.pk},
        salt=f"{GIFT_TOKEN_SALT}.{purpose}",
    )


def load_gift_token(tenant: Tenant, token: str, *, purpose: str) -> GiftGrant:
    """Persoonlijke caller controleert doel/tenant/expiry vóór elke bewuste actie.

    Read-only en zonder accountsessie; muterende callers moeten hun businessregels
    binnen hun eigen transactie opnieuw controleren. Fouten bevatten geen secrets.
    """
    _check_purpose(purpose)
    try:
        data = loads_met_oude_sleutels(
            token, salt=f"{GIFT_TOKEN_SALT}.{purpose}", max_age=GIFT_TOKEN_MAX_AGE
        )
    except (signing.BadSignature, ValueError, TypeError):
        raise InvalidGiftCredential() from None
    if (
        not isinstance(data, dict)
        or data.get("scope") != f"gift-{purpose}"
        or type(data.get("tenant")) is not int
        or data["tenant"] != tenant.pk
        or type(data.get("grant")) is not int
    ):
        raise InvalidGiftCredential()
    return _grant(tenant, data["grant"])


def mailbox_context_from_token(tenant: Tenant, token: str) -> MailboxContext:
    """Bewuste opt-in krijgt intern bewijs ná echte confirm-tokenverificatie.

    Read-only: wijzigt zelf geen consent. De mailbox komt uitsluitend uit het
    geverifieerde recht, nooit uit een los adres of een cadeaucode uit de request.
    """
    grant = load_gift_token(tenant, token, purpose="confirm")
    return MailboxContext(
        signing.dumps(
            {"scope": "newsletter-confirm", "tenant": tenant.pk, "email": grant.email},
            salt=f"{MAILBOX_PROOF_SALT}.confirm",
        )
    )
