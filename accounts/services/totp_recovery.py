"""TOTP-herstelcodes: genereren (hashed) + eenmalig verbruiken.

Vangnet als de Authenticator-telefoon kwijt is. Codes worden gehasht opgeslagen
(``make_password``) en zijn eenmalig (``used_at``). Fail-closed: onbekende/al
gebruikte code → geen toegang. De gebruikersactie wordt in de view gelogd (die
heeft request/tenant), niet hier.
"""

from __future__ import annotations

import secrets

from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone

from accounts.models import TotpRecoveryCode
from accounts.services.session_security import revoke_user_sessions

_NUM_CODES = 10


def _new_code() -> str:
    """Een leesbare herstelcode, bv. ``a1b2c3d4-e5f6a7b8`` (16 hex = 64 bit).

    64 bit zodat brute-forcen onhaalbaar is; samen met de ratelimit op de
    recovery-login (5/uur) is dit pad geen 2FA-bypass meer.
    """
    return f"{secrets.token_hex(4)}-{secrets.token_hex(4)}"


def generate_codes(user: User) -> list[str]:
    """Vervang de herstelcode-set van ``user`` door 10 verse codes.

    Geeft de plaintext-codes één keer terug (alleen de hashes blijven achter).
    Een oude set wordt weggegooid zodat er nooit twee geldige sets bestaan.
    """
    # audit: geen gebruikersactie - helper; de view (totp_enroll) logt "totp_enrolled".
    TotpRecoveryCode.objects.filter(user=user).delete()
    plain: list[str] = []
    for _ in range(_NUM_CODES):
        code = _new_code()
        plain.append(code)
        TotpRecoveryCode.objects.create(user=user, code_hash=make_password(code))
    return plain


@transaction.atomic
def consume_code(user: User, code: str) -> bool:
    """Verbruik een geldige, ongebruikte herstelcode (eenmalig). Fail-closed.

    Lege/onbekende/al gebruikte code → ``False``. Bij een match wordt ``used_at``
    gezet (de code blijft als audit-spoor staan).
    """
    # audit: geen gebruikersactie - helper; de view (totp_recovery_login) logt
    # "totp_recovery_used".
    candidate = (code or "").strip().lower()
    if not candidate:
        return False
    current = User.objects.select_for_update().get(pk=user.pk)
    if not current.is_active:
        return False
    for recovery_code in TotpRecoveryCode.objects.filter(user=current, used_at__isnull=True):
        if check_password(candidate, recovery_code.code_hash):
            # Atomair verbruiken: de conditionele update slaagt alleen als de rij nog
            # ongebruikt is. Twee gelijktijdige requests met dezelfde code -> de DB laat
            # er maar één winnen (rowcount 1); de ander krijgt 0 en faalt.
            consumed = TotpRecoveryCode.objects.filter(
                pk=recovery_code.pk, used_at__isnull=True
            ).update(used_at=timezone.now())
            if consumed == 1:
                revoke_user_sessions(current)
                return True
            return False
    return False
