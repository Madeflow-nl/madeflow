"""Auth-backend: inloggen met je voornaam naast e-mail/gebruikersnaam.

`VoornaamBackend` draait NA `ModelBackend` in `AUTHENTICATION_BACKENDS`: een
exacte username/e-mail-match wint dus altijd, en de voornaam-route komt alleen
in beeld als ModelBackend `None` geeft. De backend hergebruikt de gedeelde
resolver `find_active_staff_by_voornaam` (COMMIT_3) en is strikt tenant-gescoped
op `request.tenant` - een voornaam resolvet nooit cross-tenant.

Hij faalt ALTIJD met `None` (raist nooit), zodat Django bij een mislukte poging
het `user_login_failed`-signaal stuurt en django-axes de poging telt - precies
zoals bij de e-mail-route.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib.auth.backends import BaseBackend
from django.contrib.auth.models import User

from accounts.services.profiel import find_active_staff_by_voornaam

if TYPE_CHECKING:
    from django.http import HttpRequest


class VoornaamBackend(BaseBackend):
    """Tenant-gescoopte login op voornaam; levert alleen `authenticate`/`get_user`."""

    def authenticate(
        self,
        request: HttpRequest | None,
        username: str | None = None,
        password: str | None = None,
        **kwargs: Any,
    ) -> User | None:
        if request is None or not username or not password:
            return None
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return None

        staff = find_active_staff_by_voornaam(tenant, username)
        if staff is None:
            return None

        user = staff.user
        if user.check_password(password) and getattr(user, "is_active", True):
            return user
        return None

    def get_user(self, user_id: int) -> User | None:
        try:
            return User.objects.get(pk=user_id, is_active=True)
        except User.DoesNotExist:
            return None
