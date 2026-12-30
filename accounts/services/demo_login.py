"""Demo-login-token: gebonden aan tenant en wachtwoordstand (ISO-3).

Het token logt zonder wachtwoord in via ``/demo-login/<token>/``. Zonder binding
werkte het op elke tenant-host, bleef het 7 dagen herbruikbaar en overleefde het
een wachtwoordwijziging. Nu draagt het de tenant (``tid``) en een vingerafdruk van
de wachtwoord-hash (``pw``): het werkt alleen op de host van die tenant en sterft
zodra de gebruiker een (ander) wachtwoord instelt. Zo blijft de onboarding-link
voor een echte tenant bruikbaar tot de eigenaar zijn eigen wachtwoord kiest.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib.auth.models import User
from django.core import signing
from django.utils.crypto import constant_time_compare, salted_hmac

if TYPE_CHECKING:
    from core.models import Tenant

DEMO_LOGIN_MAX_AGE = 7 * 86400  # 7 dagen
_PW_SALT = "accounts.demo_login.pw"


def _wachtwoord_stand(user: User) -> str:
    """Korte HMAC over de wachtwoord-hash: verandert bij elke set_password()."""
    return salted_hmac(_PW_SALT, user.password).hexdigest()[:20]


def make_demo_login_token(user: User, tenant: Tenant, invite_id: int | None = None) -> str:
    """Signed demo-login-token voor ``user`` op de backoffice-host van ``tenant``."""
    return signing.dumps(
        {
            "uid": user.pk,
            "scope": "demo",
            "tid": tenant.pk,
            "pw": _wachtwoord_stand(user),
            "iid": invite_id,
        }
    )


def resolve_demo_login_token(token: str, tenant: Tenant | None) -> tuple[User, dict[str, Any]]:
    """Geef (user, payload) voor een geldig token op deze tenant.

    Fail-closed: raise ``signing.BadSignature`` bij elke afwijking (handtekening,
    leeftijd, scope, andere tenant, onbekende/inactieve user of superuser, of een
    wachtwoord dat sinds het maken van het token is gewijzigd).
    """
    data = signing.loads(token, max_age=DEMO_LOGIN_MAX_AGE)
    if not isinstance(data, dict) or data.get("scope") != "demo":
        raise signing.BadSignature("scope")
    if tenant is None or data.get("tid") != tenant.pk:
        raise signing.BadSignature("tenant")
    uid = data.get("uid")
    if not isinstance(uid, int):
        raise signing.BadSignature("user")
    user = User.objects.filter(pk=uid, is_active=True, is_superuser=False).first()
    if user is None or not constant_time_compare(str(data.get("pw", "")), _wachtwoord_stand(user)):
        raise signing.BadSignature("user")
    return user, data
