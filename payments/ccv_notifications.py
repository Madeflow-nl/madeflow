"""Notificaties van CCV: eerst bewijzen dat ze van CCV komen, dan verwerken (CCV_4d, 4e).

Een notificatie telt alleen met een geldige handtekening: ECDSA P-256 met SHA-256 over de
kale inhoud, te controleren met de publieke sleutels die CCV aanbiedt. Elke twijfel is
"niet geldig".

Verwerken handelt nooit op de inhoud van de notificatie: bij een statuswijziging wordt de
status zelf bij CCV opgehaald en die uitspraak landt. Een terminalmelding is tekst voor de
kassier en wordt alleen bewaard.

Aanname tot de simulatorproef (CCV_11): de vorm van de handtekening in de kop. Daarom
worden twee vormen gelezen (R en S aaneen, en DER), in gewone en url-veilige base64.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
from collections.abc import Mapping
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from django.core.cache import cache

from core.logging import get_logger
from payments.ccv_client import CcvClient
from payments.ccv_wire import CcvError
from payments.models import Payment
from payments.payment_landing import DEAD_PIN_STATUSES, land_pos_verdict
from payments.payment_target import payment_tenant
from payments.pin_attempt_log import SOURCE_WEBHOOK
from payments.terminal_provider_ccv import CcvTerminalProvider

logger = get_logger(__name__)

EVENT_STATUS_CHANGED = "StatusChanged"
EVENT_TERMINAL_MESSAGE = "TerminalMessageUpdate"
OUTCOME_LANDED = "landed"
OUTCOME_MESSAGE = "message"
OUTCOME_IGNORED = "ignored"
_POS_METHOD = "pointofsale"
_MAX_REFERENCE = 100
_MAX_MESSAGE = 255

HEADER_SIGNATURE = "Signature"
HEADER_KEY_ID = "JWKkeyId"
# Publieke sleutels wisselen zelden; een dag bewaren scheelt een aanroep per notificatie.
KEYS_TTL_SECONDS = 24 * 60 * 60
# Na een onbekend sleutel-id halen we de set één keer opnieuw op (sleutelwissel), daarna
# even niet: een stroom foute notificaties mag geen stroom aanroepen naar CCV worden.
REFETCH_PAUSE_SECONDS = 5 * 60

_P256_BYTES = 32


def verify_notification(body: bytes, headers: Mapping[str, str], *, client: CcvClient) -> bool:
    """Is deze notificatie aantoonbaar door CCV ondertekend?

    Waarheids-contract (fail-closed): ``True`` alleen als de handtekening over precies deze
    inhoud klopt met een EC P-256-sleutel uit CCV's sleutelset. Een ontbrekende kop, een
    onbekend sleutel-id, een onleesbare handtekening of sleutel, en een sleutelset die niet
    op te halen is, zijn allemaal ``False``. Gooit nooit een uitzondering.
    """
    signature = _header(headers, HEADER_SIGNATURE)
    key_id = _header(headers, HEADER_KEY_ID)
    if not body or not signature or not key_id:
        return False
    try:
        public_key = _public_key(key_id, client)
        if public_key is None:
            return False
        der = _signature_as_der(signature)
        if der is None:
            return False
        public_key.verify(der, body, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        return False
    except Exception:  # noqa: BLE001 - elke twijfel is "niet geldig"; zie docstring
        logger.exception("ccv_notification_verify_error")
        return False
    return True


def _header(headers: Mapping[str, str], name: str) -> str:
    value = headers.get(name)
    if value is None:
        wanted = name.lower()
        value = next((v for k, v in headers.items() if k.lower() == wanted), "")
    return value.strip() if isinstance(value, str) else ""


def _cache_key(client: CcvClient, suffix: str) -> str:
    host = hashlib.sha256(client.base_url.encode()).hexdigest()[:16]
    return f"ccv:notification-keys:{host}:{suffix}"


def _public_key(key_id: str, client: CcvClient) -> ec.EllipticCurvePublicKey | None:
    keys = cache.get(_cache_key(client, "set"))
    if keys is None:
        keys = _fetch_keys(client)
    jwk = _find(keys, key_id)
    # Onbekend id: de sleutel kan gewisseld zijn. Eén keer opnieuw ophalen per pauze.
    if jwk is None and cache.add(_cache_key(client, "refetch"), 1, REFETCH_PAUSE_SECONDS):
        jwk = _find(_fetch_keys(client), key_id)
    return _to_public_key(jwk) if jwk is not None else None


def _fetch_keys(client: CcvClient) -> list[dict[str, Any]]:
    """Haal de sleutelset op en bewaar hem. Mislukt dat, dan een lege set en geen cache."""
    try:
        keys = client.get_notification_keys()
    except CcvError:
        logger.warning("ccv_notification_keys_unavailable")
        return []
    cache.set(_cache_key(client, "set"), keys, KEYS_TTL_SECONDS)
    return keys


def _find(keys: Any, key_id: str) -> dict[str, Any] | None:
    if not isinstance(keys, list):
        return None
    return next((k for k in keys if isinstance(k, dict) and k.get("kid") == key_id), None)


def _to_public_key(jwk: Mapping[str, Any]) -> ec.EllipticCurvePublicKey | None:
    """Alleen EC P-256; elk ander type sleutel wordt niet gebruikt."""
    if jwk.get("kty") != "EC" or jwk.get("crv") != "P-256":
        return None
    x, y = _b64(str(jwk.get("x", ""))), _b64(str(jwk.get("y", "")))
    if x is None or y is None or len(x) != _P256_BYTES or len(y) != _P256_BYTES:
        return None
    return ec.EllipticCurvePublicNumbers(
        int.from_bytes(x, "big"), int.from_bytes(y, "big"), ec.SECP256R1()
    ).public_key()


def _signature_as_der(signature: str) -> bytes | None:
    raw = _b64(signature)
    if not raw:
        return None
    if len(raw) == 2 * _P256_BYTES:
        return encode_dss_signature(
            int.from_bytes(raw[:_P256_BYTES], "big"), int.from_bytes(raw[_P256_BYTES:], "big")
        )
    return raw


def _b64(value: str) -> bytes | None:
    """Ontleed gewone of url-veilige base64, met of zonder opvulling."""
    text = value.strip().replace("-", "+").replace("_", "/")
    try:
        return base64.b64decode(text + "=" * (-len(text) % 4), validate=True)
    except (binascii.Error, ValueError):
        return None


def find_notification_payment(reference: Any) -> Payment | None:
    """De pinbetaling bij CCV met deze referentie, of ``None``.

    Altijd op aanbieder plus referentie, nooit op referentie alleen: een andere aanbieder
    kan hetzelfde kenmerk uitgeven.
    """
    if not isinstance(reference, str) or not reference or len(reference) > _MAX_REFERENCE:
        return None
    return (
        Payment.objects.select_related("order__tenant")
        .filter(pos_provider=CcvTerminalProvider.key, pos_reference=reference, method=_POS_METHOD)
        .first()
    )


def handle_notification(payment: Payment, payload: Mapping[str, Any]) -> str:
    """Verwerk een notificatie waarvan de handtekening al gecontroleerd is.

    Waarheids-contract:
    - De inhoud zet nooit een status. Bij ``StatusChanged`` wordt de transactie zelf bij
      CCV gelezen en die uitspraak landt (``land_pos_verdict``); wat de notificatie over
      de nieuwe status beweert wordt niet gebruikt.
    - ``TerminalMessageUpdate``: de tekst wordt alleen bewaard als het volgnummer hoger is
      dan wat er staat, in één voorwaardelijke schrijfactie, en alleen op een levende pin.
    - Een betaling die al betaald of dood is verandert niet en kost geen aanroep naar CCV.
      Eén uitzondering: een pin die de eigenaar afschreef terwijl de uitkomst onbekend was,
      wordt bij ``StatusChanged`` wel gelezen; blijkt hij betaald, dan krijgt de eigenaar de
      melding "alsnog binnen" (de status blijft dood).
    - Onbekend type of ontbrekende velden: er gebeurt niets.

    Raises:
        CcvError: de status kon niet gelezen worden; er is niets veranderd en de afzender
            mag het later opnieuw proberen.
    """
    # audit: geen gebruikersactie - een melding van de aanbieder; het logboek van de pinpoging legt de overgang vast
    event = payload.get("eventType")
    if payment.method != _POS_METHOD:
        return OUTCOME_IGNORED
    if payment.status != "pending":
        # Afgeschreven door de eigenaar zonder dat de uitkomst bekend was: toch lezen, want
        # geld dat alsnog binnenkomt mag niet stil blijven. Er landt niets; alleen een melding.
        written_off = payment.status in DEAD_PIN_STATUSES and payment.pos_needs_human_at is not None
        if not (written_off and event == EVENT_STATUS_CHANGED):
            return OUTCOME_IGNORED
    if event == EVENT_STATUS_CHANGED:
        reading = CcvTerminalProvider().read(payment_tenant(payment), payment)
        landed = land_pos_verdict(payment, reading.verdict, source=SOURCE_WEBHOOK)
        return OUTCOME_LANDED if landed else OUTCOME_IGNORED
    if event == EVENT_TERMINAL_MESSAGE:
        return _store_terminal_message(payment, payload)
    return OUTCOME_IGNORED


def _store_terminal_message(payment: Payment, payload: Mapping[str, Any]) -> str:
    message = payload.get("message")
    number = payload.get("messageOrderNumber")
    if not isinstance(message, str) or isinstance(number, bool) or not isinstance(number, int):
        return OUTCOME_IGNORED
    text = "".join(ch for ch in message if ch.isprintable()).strip()[:_MAX_MESSAGE]
    if not text or number < 1:
        return OUTCOME_IGNORED
    updated = Payment.objects.filter(
        pk=payment.pk, status="pending", pos_terminal_message_number__lt=number
    ).update(pos_terminal_message=text, pos_terminal_message_number=number)
    if not updated:
        return OUTCOME_IGNORED
    payment.pos_terminal_message = text
    payment.pos_terminal_message_number = number
    return OUTCOME_MESSAGE
