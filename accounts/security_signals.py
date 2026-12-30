"""Alle Django-logins en gewone User-deactivaties passeren dezelfde sessiegrens."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.contrib.auth.signals import user_logged_in
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.http import HttpRequest

from accounts.services.session_security import revoke_user_sessions, stamp_authenticated_session


@receiver(user_logged_in, dispatch_uid="accounts.security_stamp_login")
def stamp_login(sender: type[User], request: HttpRequest, user: User, **kwargs: object) -> None:
    stamp_authenticated_session(request, user)


@receiver(post_save, sender=User, dispatch_uid="accounts.security_user_deactivated")
def revoke_deactivated_user(
    sender: type[User],
    instance: User,
    raw: bool = False,
    update_fields: frozenset[str] | None = None,
    **kwargs: object,
) -> None:
    if raw or (update_fields is not None and "is_active" not in update_fields):
        return
    if not instance.is_active:
        revoke_user_sessions(instance)
