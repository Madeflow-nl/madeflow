"""Eigen taalvoorkeur wijzigen; requestcaches zijn nooit schrijfautorisatie."""

from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings
from django.contrib.auth import HASH_SESSION_KEY
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpRequest
from django.utils.crypto import constant_time_compare

from accounts.models import CustomerAccount
from accounts.services.session_security import (
    KASSA_BINDING_KEY,
    session_is_current,
    tenant_session_is_current,
)
from core.hostnames import WEBSHOP_URLCONFS
from core.language_policy import require_selectable_language
from core.language_profiles import superuser_language_key
from core.models import Tenant, TenantStaff
from core.services.activity_log import log_activity
from customers.models import Customer
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import bound_session_is_current


@dataclass(frozen=True)
class LanguageChoice:
    language: str
    guest: bool = False


def _actor(request: HttpRequest) -> User | None:
    if not request.user.is_authenticated:
        return None
    user = (
        User.objects.select_for_update(no_key=True)
        .filter(pk=request.user.pk, is_active=True)
        .first()
    )
    if (
        user is None
        or not constant_time_compare(
            str(request.session.get(HASH_SESSION_KEY, "")), user.get_session_auth_hash()
        )
        or not session_is_current(request, user)
    ):
        raise PermissionDenied
    return user


def _lock_device(request: HttpRequest) -> None:
    if not bound_session_is_current(request):
        raise PermissionDenied
    if KASSA_BINDING_KEY in request.session:
        binding = request.session[KASSA_BINDING_KEY]
        # Binding is serversessie-data; geldt ook op een andere host dan de kassahost.
        device = (
            KassaTrustedDevice.objects.filter(
                pk=binding["device_id"], tenant_id=binding["tenant_id"], revoked_at__isnull=True
            )
            .select_for_update(of=("self",), no_key=True)
            .first()
        )
        if device is None:
            raise PermissionDenied


def _save_profile(
    profile: Customer | TenantStaff,
    *,
    language: str,
    tenant: Tenant,
    actor: User,
    request: HttpRequest,
) -> None:
    previous = profile.language_preference
    if previous == language:
        return
    profile.language_preference = language
    profile.save(update_fields=["language_preference"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="language_preference_updated",
        target_type="customer" if isinstance(profile, Customer) else "tenant_staff",
        target_id=profile.pk,
        changes={"language_preference": {"old": previous, "new": language}},
        request=request,
    )
    if isinstance(profile, Customer):
        from recurring_orders.services.language_preference import wijzig_toekomstige_taal

        # Expliciete keuze van de klant: lopende vaste bestellingen volgen voor
        # toekomstige leveringen (COMMIT_59); bestaande bestellingen blijven zoals ze zijn.
        wijzig_toekomstige_taal(
            tenant=tenant, customer=profile, language=language, actor=actor, request=request
        )


def _profile(
    request: HttpRequest, *, tenant: Tenant, actor: User, shop: bool
) -> Customer | TenantStaff | None:
    # Beide sessierelaties vastzetten vóór controle; dit deelt de lock met deactivatie.
    staff: TenantStaff | None = (
        TenantStaff.objects.for_tenant(tenant)
        .select_for_update(of=("self",))
        .filter(user=actor)
        .first()
    )
    account = (
        CustomerAccount.objects.filter(tenant=tenant, user=actor)
        .select_for_update(of=("self",))
        .first()
    )
    if not tenant_session_is_current(request, actor):
        raise PermissionDenied
    if shop:
        if account is None:
            return None
        if not account.is_active:
            raise PermissionDenied
        customer: Customer | None = (
            Customer.objects.for_tenant(tenant)
            .select_for_update()
            .filter(pk=account.customer_id)
            .first()
        )
        if customer is None:
            raise PermissionDenied
        return customer
    if staff is not None and staff.is_active:
        return staff
    if actor.is_superuser:
        return None
    raise PermissionDenied


@transaction.atomic
def set_language_preference(*, request: HttpRequest, language: str) -> LanguageChoice:
    """Locks: user, tenant, staff, account, customer, device; profiel en audit samen."""
    # audit: gast/sessiekeuze is geen profielwijziging; echte writes loggen in _save_profile.
    urlconf = getattr(request, "urlconf", settings.ROOT_URLCONF)
    shop = urlconf in WEBSHOP_URLCONFS
    if not shop and urlconf not in {"bakery_backoffice.urls", "kassa.urls"}:
        raise PermissionDenied
    actor = _actor(request)
    current: Tenant | None = getattr(request, "tenant", None)
    if current is None:
        raise PermissionDenied
    # tenant-unscoped: tenant-ID komt uitsluitend uit hostrouting, nooit uit formulierinput.
    tenant = (
        Tenant.objects.select_for_update(no_key=True).filter(pk=current.pk, is_active=True).first()
    )
    if tenant is None:
        raise PermissionDenied
    code = require_selectable_language(tenant, language)
    if actor is None:
        if not shop:
            raise PermissionDenied
        return LanguageChoice(code, guest=True)
    profile = _profile(request, tenant=tenant, actor=actor, shop=shop)
    _lock_device(request)
    if profile is not None:
        _save_profile(profile, language=code, tenant=tenant, actor=actor, request=request)
    elif shop:
        return LanguageChoice(code, guest=True)
    else:
        request.session[superuser_language_key(request)] = code
    return LanguageChoice(code)
