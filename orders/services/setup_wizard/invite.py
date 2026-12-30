"""De uitnodiging voor de boekhouder (PLAN_BOEKHOUDWIZARD, W9a).

Sinds 2 dec 2026 (keuze eigenaar) zonder link: de mail geeft het vaste adres van de bakkerij en
een code (zie ``CODE_ENTRY_PATH``). Hieronder heet de code soms nog "link" of "token".

De eigenaar kiest welke stappen zijn boekhouder invult en stuurt een link. Alleen de hash van de
link staat in de database; de link zelf gaat één keer de mail in. Een link werkt 14 dagen en één
keer, en een nieuwe link of intrekken maakt de vorige dood. De boekhouder kan nooit opslaan en
starten: dat blijft van de eigenaar (besluit 4, 30 nov 2026).

Patroon: ``kassa/services/printbrug.py`` (vorm controleren vóór de query, fail-closed opzoeken).
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any, TypeGuard
from uuid import uuid4

from django.db import transaction
from django.utils import timezone

from core.services.activity_log import log_activity
from orders.models import AccountantInvite
from orders.services.accounting_delivery_state import last_place
from orders.services.setup_wizard.contract import (
    STEP_INVOICES,
    STEP_JOURNALS,
    STEP_MONEY,
    STEP_REVENUE_VAT,
    STEP_START_DATE,
    GuestConnectPlug,
)
from orders.services.setup_wizard.flow import WizardState, wizard_state
from orders.services.setup_wizard.registry import plug_for

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant

INVITE_DAYS = 14
# Wat een boekhouder mag invullen. Koppelen en de administratie blijven van de eigenaar.
INVITABLE_STEPS = (STEP_START_DATE, STEP_JOURNALS, STEP_REVENUE_VAT, STEP_MONEY, STEP_INVOICES)
# Het pad van de boekhouderpagina (W9b registreert hem onder ``orders:``).
ACCOUNTANT_PATH = "/orders/boekhouder/{token}/"
# Vast adres waar de boekhouder de code invult (keuze eigenaar 2 dec 2026: geen link in de mail,
# tegen nepmails en spamfilters). Het eigen adres van de bakkerij: zo staat het altijd op de goede
# installatie en ziet de boekhouder van wie het komt.
CODE_ENTRY_PATH = "/boekhouder/"
# Code als de cadeaubonnen (gifts.services.credentials): geen 0/1/I/L/O, in groepjes van vier, zodat
# core.sentry_filter._GIFT_CODE hem uit tekst poetst. 12 tekens uit 31 is ongeveer 59 bits.
_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
_CODE_LENGTH = 12
_CODE_PATTERN = re.compile(rf"^[{_CODE_ALPHABET}]{{{_CODE_LENGTH}}}$")
# Links van voor 2 dec 2026 blijven werken tot ze verlopen.
_LEGACY_PATTERN = re.compile(r"^bhw_[A-Za-z0-9_-]{43}$")


class InviteRefused(Exception):
    """Uitnodigen geweigerd; de tekst zegt waarom. Er is niets aangemaakt of verstuurd."""


@dataclass(frozen=True, slots=True)
class IssuedInvite:
    """Eenmalig resultaat: de ruwe link staat bewust niet in ``repr``."""

    invite: AccountantInvite
    raw_token: str = field(repr=False)
    mail_sent: bool = False


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def is_valid_shape(raw_token: object) -> TypeGuard[str]:
    return isinstance(raw_token, str) and (
        _CODE_PATTERN.fullmatch(raw_token) is not None
        or _LEGACY_PATTERN.fullmatch(raw_token) is not None
    )


def new_code() -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_CODE_LENGTH))


def normalize_code(typed: object) -> str:
    """Wat de boekhouder intypt, zonder streepjes en spaties, in hoofdletters."""
    return re.sub(r"[^A-Za-z0-9]", "", str(typed or "")).upper()


def format_code(code: str) -> str:
    """``ABCDEFGHJKMN`` -> ``ABCD-EFGH-JKMN``: zo staat hij in de mail en bij de eigenaar."""
    return "-".join(code[i : i + 4] for i in range(0, len(code), 4))


def entry_address(tenant: Tenant) -> str:
    """Het adres zonder schema, zoals de boekhouder het intypt: ``bakkerij.nl/boekhouder``."""
    host = re.sub(r"^https?://", "", tenant.get_backoffice_url()).rstrip("/")
    return host + CODE_ENTRY_PATH.rstrip("/")


def _open(tenant: Tenant) -> Any:
    return AccountantInvite.objects.for_tenant(tenant).filter(
        used_at__isnull=True, revoked_at__isnull=True, expires_at__gt=timezone.now()
    )


def active_invite(tenant: Tenant) -> AccountantInvite | None:
    """De link die nu werkt, voor "Wacht op je boekhouder" bij de eigenaar."""
    invite: AccountantInvite | None = _open(tenant).order_by("-created_at").first()
    return invite


def find_invite(*, tenant: Tenant | None, raw_token: object) -> AccountantInvite | None:
    """De werkende uitnodiging bij deze link binnen deze bakkerij, anders ``None``.

    Misvormde link of geen bakkerij: geen query. Onbekend, verlopen, gebruikt, ingetrokken of van
    een andere bakkerij: ``None``.
    """
    if tenant is None or not is_valid_shape(raw_token):
        return None
    invite: AccountantInvite | None = _open(tenant).filter(token_hash=hash_token(raw_token)).first()
    return invite


@transaction.atomic
def guest_may_connect(state: WizardState) -> bool:
    """Mag de boekhouder dit pakket zelf koppelen (V6)? De eigenaar ziet de keuze alleen dan.

    Nog niet gekoppeld, het pakket kan het, en er is nooit iets naartoe verstuurd: na een eerdere
    verzending koppelt de eigenaar zelf, anders kan een andere administratie de boeken overnemen
    (koude blik 4 dec 2026, 5; proef op test 4 dec: de code werd verstuurd maar werkte nooit).
    """
    if state.connected or state.other_package or not state.package:
        return False
    if not isinstance(plug_for(state.package), GuestConnectPlug):
        return False
    config = state.config
    if config is None:
        return True
    return not (
        last_place(config.tenant_id, state.package) or last_place(config.tenant_id, config.provider)
    )


def create_invite(
    *,
    tenant: Tenant,
    email: str,
    steps: list[str],
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
    may_connect: bool = False,
) -> IssuedInvite:
    """Maak een link voor de gekozen stappen en mail hem. Een vorige open link gaat dood.

    ``may_connect``: de boekhouder koppelt het pakket zelf (V6); alleen als ``guest_may_connect``.
    """
    state = wizard_state(tenant)
    if may_connect and not state.connected and not guest_may_connect(state):
        raise InviteRefused("Koppel dit pakket zelf; daarna vult je boekhouder de rest in.")
    may_connect = may_connect and not state.connected
    if not state.connected and not may_connect:
        raise InviteRefused("Koppel eerst je pakket; daarna kan je boekhouder de rest invullen.")
    present = {step.kind for step in state.all_steps}
    chosen = [kind for kind in INVITABLE_STEPS if kind in steps and kind in present]
    if not chosen or len(chosen) != len(set(steps)):
        raise InviteRefused("Kies minstens één stap die je boekhouder mag invullen.")
    email = email.strip()
    if not email:
        raise InviteRefused("Vul het e-mailadres van je boekhouder in.")
    _open(tenant).select_for_update().update(revoked_at=timezone.now())
    raw_token = new_code()
    invite = AccountantInvite.objects.create(
        tenant=tenant,
        email=email,
        steps=chosen,
        may_connect=may_connect,
        token_hash=hash_token(raw_token),
        expires_at=timezone.now() + timedelta(days=INVITE_DAYS),
        created_by=actor if getattr(actor, "is_authenticated", False) else None,  # type: ignore[misc]
    )
    log_activity(
        tenant=tenant,
        actor=actor,
        action="accountant_invited",
        target_type="accountant_invite",
        target_id=invite.pk,
        target_label=f"Boekhoudwizard: boekhouder uitgenodigd ({len(chosen)} stappen)",
        request=request,
    )
    package = state.config.get_provider_display() if state.config else ""
    sent = _send_invite_mail(tenant, invite, raw_token, package)
    return IssuedInvite(invite=invite, raw_token=raw_token, mail_sent=sent)


@transaction.atomic
def revoke_invites(
    *,
    tenant: Tenant,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> int:
    """Trek elke werkende link in; ``0`` als er geen was."""
    open_ids = list(_open(tenant).select_for_update().values_list("pk", flat=True))
    if not open_ids:
        return 0
    AccountantInvite.objects.for_tenant(tenant).filter(pk__in=open_ids).update(
        revoked_at=timezone.now()
    )
    log_activity(
        tenant=tenant,
        actor=actor,
        action="accountant_invite_revoked",
        target_type="accountant_invite",
        target_id=open_ids[-1],
        target_label="Boekhoudwizard: link voor de boekhouder ingetrokken",
        request=request,
    )
    return len(open_ids)


def finished_invite(tenant: Tenant) -> AccountantInvite | None:
    """De laatste link die de boekhouder heeft afgerond, zolang er nog een concept is en er geen
    nieuwere link loopt: "Je boekhouder is klaar" bij de eigenaar."""
    from orders.services.setup_wizard.draft import get_draft

    latest: AccountantInvite | None = (
        AccountantInvite.objects.for_tenant(tenant).order_by("-created_at").first()
    )
    if latest is None or latest.used_at is None or get_draft(tenant) is None:
        return None
    return latest


@transaction.atomic
def finish_invite(*, tenant: Tenant, raw_token: object, request: HttpRequest | None = None) -> bool:
    """De boekhouder is klaar: de link gaat dood en de eigenaar krijgt bericht (bel en mail).

    ``False`` als de link niet (meer) werkt; dan gebeurt er niets. Opslaan en starten blijft van
    de eigenaar: hier wordt niets in de koppeling bewaard.
    """
    invite = find_invite(tenant=tenant, raw_token=raw_token)
    if invite is None:
        return False
    locked = (
        AccountantInvite.objects.for_tenant(tenant)
        .select_for_update()
        .filter(pk=invite.pk, used_at__isnull=True, revoked_at__isnull=True)
        .first()
    )
    if locked is None:
        return False
    locked.used_at = timezone.now()
    locked.save(update_fields=["used_at"])
    log_activity(
        tenant=tenant,
        actor=None,
        action="accountant_finished",
        target_type="accountant_invite",
        target_id=locked.pk,
        target_label="Boekhoudwizard: boekhouder is klaar, wacht op de eigenaar",
        request=request,
    )
    transaction.on_commit(lambda: _tell_owner(tenant, locked))
    return True


def _review_url(tenant: Tenant) -> str:
    from django.urls import reverse

    from orders.services.setup_wizard.contract import STEP_REVIEW

    number = wizard_state(tenant).number_of(STEP_REVIEW)
    return f"{tenant.get_backoffice_url()}{reverse('orders:setup_wizard')}?step={number}"


DONE_TEXT = "Je boekhouder is klaar. Kijk het na en klik op Opslaan en starten."
# Koppelde de boekhouder zelf (V6), dan staat de koppeling op slot tot de eigenaar bevestigt.
APPROVE_TEXT = (
    "Je boekhouder is klaar en koppelde de administratie {label}. Is dat de jouwe? "
    'Zet het vinkje "Dit is mijn administratie" aan en klik op Bevestigen. '
    "Tot dan gaat er niets naar je boekhouding."
)


def _tell_owner(tenant: Tenant, invite: AccountantInvite) -> None:
    """Bel en mail aan de eigenaar(s). Een mislukte mail laat de bel staan."""
    from alerts.services import AlertService
    from core.models import TenantStaff
    from core.services.platform_contact import platform_sender
    from notifications.services import send_email
    from orders.services.setup_wizard.approval import pending_approval

    link = _review_url(tenant)
    approval = pending_approval(tenant)
    administration = approval.label if approval else ""
    AlertService.create(
        tenant,
        "accountant_finished",
        "Je boekhouder is klaar",
        APPROVE_TEXT.format(label=administration) if administration else DONE_TEXT,
        link=link,
        related_object_type="accountant_invite",
        related_object_id=invite.pk,
    )
    from_email, reply_to = platform_sender()
    owners = TenantStaff.objects.for_tenant(tenant).filter(
        role=TenantStaff.ROLE_OWNER, is_active=True
    )
    for staff in owners.select_related("user"):
        if not staff.user.email:
            continue
        send_email(
            template_name="emails/accountant_done.html",
            context={
                "subject": "Je boekhouder is klaar",
                "name": staff.user.get_full_name() or staff.user.email,
                "tenant_name": tenant.name,
                "review_url": link,
                "administration": administration,
            },
            recipient_email=staff.user.email,
            subject="Je boekhouder is klaar",
            from_email=from_email,
            reply_to=reply_to,
            tenant=None,
            email_type="accountant_finished",
        )


def _send_invite_mail(
    tenant: Tenant, invite: AccountantInvite, raw_token: str, package: str = ""
) -> bool:
    """Mail van de bakkerij zelf (huisstijl, afzender van de bakkerij), met de link erin."""
    from branding.models import BrandKit
    from notifications.context import _build_brand_context
    from notifications.services import send_email
    from notifications.services.communication_context import context_voor_queue

    subject = f"{tenant.name} vraagt je de boekhouding in MadeFlow in te richten"
    context = _build_brand_context(tenant, BrandKit.load(tenant))
    context.update(
        {
            "subject": subject,
            "preheader": subject,
            "code": format_code(raw_token),
            "entry_address": entry_address(tenant),
            "invite_days": INVITE_DAYS,
            "expires_at": invite.expires_at,
            "package": package or "het boekhoudpakket",
            # Proeflezing 4 dec 2026: "je hoeft niet in te loggen" botste met het inloggen bij het pakket.
            "may_connect": invite.may_connect,
        }
    )
    return send_email(
        template_name="emails/accountant_invite.html",
        context=context,
        recipient_email=invite.email,
        subject=subject,
        tenant=tenant,
        email_type="accountant_invite",
        # Eigen event zonder link of adres in de sleutel.
        communication_context=context_voor_queue(
            tenant=tenant,
            event_key=f"accountant-invite:{invite.pk}:{uuid4().hex}",
            recipient=invite.email,
        ),
    )
