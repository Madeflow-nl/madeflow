"""Eén controle voor de publieke, gedeelde demo-identiteit bij bootstrap en login."""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError

from accounts.models import CustomerAccount
from core.models import Tenant, TenantStaff


class DemoIdentityError(ValueError):
    """Configuratie of account is ongeschikt voor een publiek gedeelde login."""


def _check_user(user: User) -> None:
    if not user.is_active or not user.is_staff or user.is_superuser or user.has_usable_password():
        raise DemoIdentityError(
            "Demoaccount moet actief, staff en zonder wachtwoord of superrechten zijn."
        )
    if user.groups.exists() or user.user_permissions.exists():
        raise DemoIdentityError("Demoaccount mag geen groepen of directe permissies hebben.")
    # tenant-unscoped: rechtencontrole voor uitsluitend deze user over al diens relaties.
    if TenantStaff.objects.filter(user=user, tenant__is_demo=False).exists():
        raise DemoIdentityError("Demoaccount is gekoppeld aan een echte tenant.")
    # tenant-unscoped: een publieke gedeelde identiteit mag nergens een klantaccount hebben.
    if CustomerAccount.objects.filter(user=user).exists():
        raise DemoIdentityError("Demoaccount mag geen klantaccount hebben.")


def get_demo_user(tenant: Tenant | None, *, require_membership: bool) -> User | None:
    """Valideer zonder writes; alleen bootstrap mag een ontbrekend account/lidmaatschap aanvullen."""
    username = getattr(settings, "DEMO_AUTO_LOGIN_USERNAME", "")
    if not isinstance(username, str) or not username.strip():
        raise DemoIdentityError("Een expliciete demo-gebruikersnaam is vereist.")
    try:
        User._meta.get_field("username").clean(username, None)
    except ValidationError as error:
        raise DemoIdentityError("De demo-gebruikersnaam is ongeldig.") from error
    if tenant is None or not tenant.is_demo or not tenant.is_active:
        raise DemoIdentityError("Een actieve demo-tenant is vereist.")
    user = User.objects.filter(username=username).first()
    if user is None:
        return None
    _check_user(user)
    membership = TenantStaff.objects.for_tenant(tenant).filter(user=user).first()
    if (membership is None and require_membership) or (
        membership is not None and not membership.is_active
    ):
        raise DemoIdentityError("Actief lidmaatschap van deze demo-tenant is vereist.")
    return user
