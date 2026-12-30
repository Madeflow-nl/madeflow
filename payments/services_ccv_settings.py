"""De CCV-instellingen van een bakkerij: de sleutel, en straks de terminals (CCV_7).

De sleutel is van de bakkerij zelf en wordt versleuteld bewaard. Hij wordt pas opgeslagen
nadat CCV hem heeft aangenomen: een typefout mag nooit een werkende kassa stilleggen.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from django.utils import timezone
from django.utils.translation import gettext

from core.logging import get_logger
from core.services.activity_log import log_activity
from payments.ccv_client import CcvClient, key_is_allowed
from payments.ccv_wire import CcvError, CcvTransport
from payments.models import LIVE_PAYMENT_INTENT_Q, MollieTerminal, Payment, TenantPaymentSettings
from payments.services_pin_unconfirmed import is_active_owner

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant
    from orders.models.location import PickupLocation

logger = get_logger(__name__)

_POS_METHOD = "pointofsale"
_TERMINAL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_MAX_PORT = 65535


class CcvSettingsError(Exception):
    """De wijziging is geweigerd; er is niets veranderd. De tekst is voor de eigenaar."""


def may_manage_ccv(actor: AbstractBaseUser | AnonymousUser | None, tenant: Tenant) -> bool:
    """Mag deze gebruiker de CCV-instellingen van deze bakkerij wijzigen?

    Een actieve eigenaar van de bakkerij, of een beheerder van het platform (zelfde regel als
    ``role_required`` aan de buitendeur).
    """
    if actor is not None and getattr(actor, "is_superuser", False):
        return True
    return is_active_owner(actor, tenant)


def save_ccv_api_key(
    tenant: Tenant,
    api_key: str,
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
    transport: CcvTransport | None = None,
) -> TenantPaymentSettings:
    """Sla de CCV-sleutel op nadat CCV hem heeft aangenomen.

    Waarheids-contract (fail-closed):
    - Alleen wie de instellingen mag beheren.
    - Geen testsleutel: geweigerd zonder CCV aan te roepen (slot tot CCV_6c/6d).
    - CCV weigert de sleutel, of is niet bereikbaar: er wordt niets opgeslagen en een
      bestaande, werkende sleutel blijft staan.
    - De sleutel komt in geen log en niet in het activiteitenlog.

    Raises:
        CcvSettingsError: geweigerd; de tekst zegt waarom.
    """
    if not may_manage_ccv(actor, tenant):
        raise CcvSettingsError(gettext("Alleen de eigenaar kan de CCV-sleutel wijzigen."))
    api_key = api_key.strip()
    if not api_key:
        raise CcvSettingsError(gettext("Vul de CCV-sleutel in."))
    if not key_is_allowed(api_key):
        logger.warning("ccv_key_not_test", tenant=tenant.pk)
        raise CcvSettingsError(
            gettext(
                "Dit is geen testsleutel. Echt pinnen via CCV kan nog niet; "
                "vul de testsleutel in (die begint met t_). Er is niets gewijzigd."
            )
        )
    try:
        accepted = CcvClient(api_key, transport=transport).verify_key()
    except CcvError as exc:
        logger.warning("ccv_key_check_unavailable", tenant=tenant.pk, status_code=exc.status_code)
        raise CcvSettingsError(
            gettext("CCV is nu niet bereikbaar. Probeer het later opnieuw; er is niets gewijzigd.")
        ) from exc
    if not accepted:
        logger.warning("ccv_key_refused", tenant=tenant.pk)
        raise CcvSettingsError(gettext("CCV heeft deze sleutel geweigerd. Er is niets gewijzigd."))
    settings, _created = TenantPaymentSettings.objects.get_or_create(tenant=tenant)
    had_key = bool(settings.ccv_api_key)
    settings.ccv_api_key = api_key
    settings.ccv_api_key_checked_at = timezone.now()
    settings.save(update_fields=["ccv_api_key", "ccv_api_key_checked_at"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="ccv_sleutel_vervangen" if had_key else "ccv_sleutel_ingesteld",
        target_type="payment_settings",
        target_id=settings.pk,
        target_label="CCV-sleutel",
        request=request,
    )
    return settings


def remove_ccv_api_key(
    tenant: Tenant,
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> None:
    """Verwijder de CCV-sleutel; kan alleen als er geen CCV-terminal meer gekoppeld is.

    Raises:
        CcvSettingsError: geen eigenaar, of er hangt nog een terminal aan.
    """
    if not may_manage_ccv(actor, tenant):
        raise CcvSettingsError(gettext("Alleen de eigenaar kan de CCV-sleutel wijzigen."))
    has_terminals = (
        MollieTerminal.objects.for_tenant(tenant)
        .filter(provider=MollieTerminal.PROVIDER_CCV)
        .exists()
    )
    if has_terminals:
        raise CcvSettingsError(
            gettext("Ontkoppel eerst de CCV-terminals voordat je de sleutel verwijdert.")
        )
    settings = TenantPaymentSettings.objects.filter(tenant=tenant).first()
    if settings is None or not settings.ccv_api_key:
        return
    settings.ccv_api_key = ""
    settings.ccv_api_key_checked_at = None
    settings.save(update_fields=["ccv_api_key", "ccv_api_key_checked_at"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="ccv_sleutel_verwijderd",
        target_type="payment_settings",
        target_id=settings.pk,
        target_label="CCV-sleutel",
        request=request,
    )


def link_ccv_terminal(
    tenant: Tenant,
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    terminal_id: str,
    management_system_id: str,
    label: str,
    location: PickupLocation,
    ip: str | None = None,
    port: int | None = None,
    request: HttpRequest | None = None,
) -> MollieTerminal:
    """Koppel een CCV-terminal aan een locatie. CCV kan een terminal niet opvragen, dus de
    eigenaar vult de gegevens in die hij van CCV kreeg; er gaat geen aanroep naar buiten.

    Waarheids-contract (fail-closed vangnet, ADR-0002 regel 2):
    - Alleen wie de instellingen mag beheren, en alleen met een opgeslagen sleutel.
    - De locatie hoort bij deze bakkerij.
    - Ip en poort alleen samen (de browser maakt de terminal dan wakker).
    - Een terminal-id kan bij CCV maar één keer per bakkerij gekoppeld zijn; naast een
      Mollie-terminal met hetzelfde id mag wel.

    Raises:
        CcvSettingsError: geweigerd; de tekst zegt waarom.
    """
    if not may_manage_ccv(actor, tenant):
        raise CcvSettingsError(
            gettext("Alleen de eigenaar kan een CCV-terminal koppelen of ontkoppelen.")
        )
    settings = TenantPaymentSettings.objects.filter(tenant=tenant).first()
    if settings is None or not settings.ccv_api_key:
        raise CcvSettingsError(
            gettext("Sla eerst een CCV-sleutel op voordat je een terminal koppelt.")
        )
    if location.tenant_id != tenant.pk:
        raise CcvSettingsError(gettext("Deze locatie hoort niet bij deze bakkerij."))
    terminal_id = terminal_id.strip()
    if not _TERMINAL_ID.fullmatch(terminal_id):
        raise CcvSettingsError(
            gettext("Het terminal-id mag alleen letters, cijfers, punten en streepjes bevatten.")
        )
    if bool(ip) != bool(port) or (port is not None and not 0 < port <= _MAX_PORT):
        raise CcvSettingsError(
            gettext("Vul ip-adres en poort allebei in, of laat ze allebei leeg.")
        )
    provider = MollieTerminal.PROVIDER_CCV
    already = MollieTerminal.objects.for_tenant(tenant).filter(
        provider=provider, mollie_terminal_id=terminal_id
    )
    if already.exists():
        raise CcvSettingsError(gettext("Deze CCV-terminal is al gekoppeld."))
    terminal = MollieTerminal.objects.create(
        tenant=tenant,
        provider=provider,
        location=location,
        mollie_terminal_id=terminal_id,
        management_system_id=management_system_id.strip(),
        label=label.strip(),
        ip=ip or None,
        port=port or None,
        # CCV's sleutel zegt zelf of hij een testsleutel is (voorvoegsel t_).
        mode=(
            MollieTerminal.MODE_TEST
            if settings.ccv_api_key.startswith("t_")
            else MollieTerminal.MODE_LIVE
        ),
    )
    log_activity(
        tenant=tenant,
        actor=actor,
        action="ccv_terminal_gekoppeld",
        target_type="mollie_terminal",
        target_id=terminal.pk,
        target_label=terminal.label or terminal_id,
        changes={"locatie": location.name, "terminal_id": terminal_id},
        request=request,
    )
    return terminal


def unlink_ccv_terminal(
    tenant: Tenant,
    terminal_pk: int,
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> None:
    """Ontkoppel een CCV-terminal van deze bakkerij; niet zolang er een pin op loopt.

    Raises:
        CcvSettingsError: geen eigenaar, onbekende koppeling, of een levende pin.
    """
    if not may_manage_ccv(actor, tenant):
        raise CcvSettingsError(
            gettext("Alleen de eigenaar kan een CCV-terminal koppelen of ontkoppelen.")
        )
    terminal = (
        MollieTerminal.objects.for_tenant(tenant)
        .filter(pk=terminal_pk, provider=MollieTerminal.PROVIDER_CCV)
        .first()
    )
    if terminal is None:
        raise CcvSettingsError(gettext("Koppeling niet gevonden."))
    busy = Payment.objects.filter(
        LIVE_PAYMENT_INTENT_Q,
        order__tenant=tenant,
        method=_POS_METHOD,
        metadata__terminal_id=terminal.mollie_terminal_id,
    ).exists()
    if busy:
        raise CcvSettingsError(
            gettext("Er loopt nog een pinbetaling op deze terminal. Wacht tot die klaar is.")
        )
    label, terminal_id = terminal.label or terminal.mollie_terminal_id, terminal.mollie_terminal_id
    terminal.delete()
    log_activity(
        tenant=tenant,
        actor=actor,
        action="ccv_terminal_ontkoppeld",
        target_type="mollie_terminal",
        target_id=terminal_pk,
        target_label=label,
        changes={"terminal_id": terminal_id},
        request=request,
    )
