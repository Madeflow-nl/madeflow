"""Boncodes: twaalf tekens, willekeurig, per bakkerij uniek via een digest.

De code is geld. Hij komt nooit in een log of foutmelding; opzoeken gaat via de digest
en lijsten tonen alleen de laatste vier tekens. Een boncode is nooit ook een actiecode
(``promotions.PromoCode``): beide komen aan de kassa in hetzelfde veld binnen.
"""

from __future__ import annotations

import hashlib
import secrets

from core.models import Tenant
from gifts.services.credentials import CODE_ALPHABET
from promotions.models import PromoCode
from vouchers.models import GiftVoucher

CODE_LENGTH = 12
_BLOCK = 4
_ATTEMPTS = 10


class VoucherCodeError(RuntimeError):
    """Er kon geen vrije code getrokken worden (praktisch onbereikbaar)."""


def normalize_voucher_code(raw: object) -> str | None:
    """Handmatige of gescande invoer naar de twaalf codetekens; ``None`` bij alles daarbuiten."""
    if not isinstance(raw, str):
        return None
    code = "".join(raw.split()).replace("-", "").upper()
    if len(code) != CODE_LENGTH or any(char not in CODE_ALPHABET for char in code):
        return None
    return code


def display_voucher_code(code: str) -> str:
    """``XXXX-XXXX-XXXX`` voor bon, scherm en mail; ongeldige invoer geeft een lege tekst."""
    normalized = normalize_voucher_code(code)
    if normalized is None:
        return ""
    return "-".join(normalized[i : i + _BLOCK] for i in range(0, CODE_LENGTH, _BLOCK))


def voucher_digest(tenant: Tenant, code: str) -> str:
    """Opzoeksleutel per bakkerij; een ongeldige code geeft een digest die nergens bij hoort."""
    normalized = normalize_voucher_code(code) or ""
    return hashlib.sha256(f"voucher:{tenant.pk}:{normalized}".encode()).hexdigest()


def _random_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def new_voucher_code(tenant: Tenant) -> str:
    """Trek een code die bij deze bakkerij nog geen bon en geen actiecode is.

    De unieke sleutel op ``(tenant, code_digest)`` blijft het sluitstuk bij een race.
    """
    for _attempt in range(_ATTEMPTS):
        code = _random_code()
        if GiftVoucher.objects.filter(
            tenant=tenant, code_digest=voucher_digest(tenant, code)
        ).exists():
            continue
        if PromoCode.objects.filter(tenant=tenant, code=code).exists():
            continue
        return display_voucher_code(code)
    raise VoucherCodeError("geen vrije boncode gevonden")


def find_voucher(tenant: Tenant, code: object, *, lock: bool = False) -> GiftVoucher | None:
    """De bon van déze bakkerij bij een code, of ``None``. Met ``lock`` onder rijslot."""
    normalized = normalize_voucher_code(code)
    if normalized is None:
        return None
    qs = GiftVoucher.objects.filter(tenant=tenant, code_digest=voucher_digest(tenant, normalized))
    if lock:
        qs = qs.select_for_update()
    voucher: GiftVoucher | None = qs.first()
    return voucher


def is_voucher_code(tenant: Tenant, code: object) -> bool:
    """Bestaat er bij deze bakkerij een bon met deze code (ongeacht saldo of stand)."""
    return find_voucher(tenant, code) is not None
