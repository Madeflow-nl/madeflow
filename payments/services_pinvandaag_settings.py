"""De Pin Vandaag-instellingen van een bakkerij: de sleutel (PV_7a).

De sleutel komt uit PinPortal, is van de bakkerij zelf en wordt versleuteld bewaard. Hij
wordt pas opgeslagen nadat Pin Vandaag hem heeft aangenomen: een typefout mag nooit een
werkende kassa stilleggen.

De controle is één ``last_transaction`` op een terminal die de eigenaar opgeeft: die
aanroep leest alleen en kan niets laten afschrijven. Daarom mag hij ook als het slot
``PINVANDAAG_LIVE_ALLOWED`` nog dicht staat; het slot zit op het pinnen zelf
(``payments.pinvandaag_client.client_for_tenant``).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext

from core.logging import get_logger
from core.services.activity_log import log_activity
from payments.models import LIVE_PAYMENT_INTENT_Q, MollieTerminal, Payment, TenantPaymentSettings
from payments.pinvandaag_client import PinVandaagClient
from payments.pinvandaag_wire import PinVandaagError, PvTransport
from payments.services_ccv_settings import may_manage_ccv

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant
    from orders.models.location import PickupLocation

logger = get_logger(__name__)

_POS_METHOD = "pointofsale"
_TERMINAL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_KEY_REFUSED = frozenset({401, 403})
_TERMINAL_UNKNOWN = frozenset({404})


class PinVandaagSettingsError(Exception):
    """De wijziging is geweigerd; er is niets veranderd. De tekst is voor de eigenaar."""


def may_manage_pinvandaag(actor: AbstractBaseUser | AnonymousUser | None, tenant: Tenant) -> bool:
    """Mag deze gebruiker de Pin Vandaag-instellingen wijzigen? Zelfde regel als bij CCV."""
    return may_manage_ccv(actor, tenant)


def save_pinvandaag_api_key(
    tenant: Tenant,
    api_key: str,
    *,
    terminal_id: str,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
    transport: PvTransport | None = None,
) -> TenantPaymentSettings:
    """Sla de Pin Vandaag-sleutel op nadat Pin Vandaag hem heeft aangenomen.

    Waarheids-contract (fail-closed):
    - Alleen wie de instellingen mag beheren.
    - Pin Vandaag weigert de sleutel, kent de terminal niet, of is niet bereikbaar: er wordt
      niets opgeslagen en een bestaande, werkende sleutel blijft staan.
    - De sleutel komt in geen log, geen foutmelding en niet in het activiteitenlog.

    Raises:
        PinVandaagSettingsError: geweigerd; de tekst zegt waarom.
    """
    if not may_manage_pinvandaag(actor, tenant):
        raise PinVandaagSettingsError(
            gettext("Alleen de eigenaar kan de Pin Vandaag-sleutel wijzigen.")
        )
    api_key, terminal_id = api_key.strip(), terminal_id.strip()
    if not api_key:
        raise PinVandaagSettingsError(gettext("Vul de Pin Vandaag-sleutel in."))
    if not terminal_id:
        raise PinVandaagSettingsError(
            gettext("Vul het terminal-ID in; daarmee controleren we de sleutel.")
        )
    try:
        PinVandaagClient(api_key, transport=transport).last_transaction(terminal_id=terminal_id)
    except PinVandaagError as exc:
        if exc.status_code in _KEY_REFUSED:
            logger.warning("pinvandaag_key_refused", tenant=tenant.pk)
            raise PinVandaagSettingsError(
                gettext("Pin Vandaag heeft deze sleutel geweigerd. Er is niets gewijzigd.")
            ) from exc
        if exc.status_code in _TERMINAL_UNKNOWN or exc.definitive:
            logger.warning("pinvandaag_key_check_terminal", tenant=tenant.pk)
            raise PinVandaagSettingsError(
                gettext(
                    "Pin Vandaag kent dit terminal-ID niet bij deze sleutel. "
                    "Er is niets gewijzigd."
                )
            ) from exc
        logger.warning("pinvandaag_key_check_unavailable", tenant=tenant.pk)
        raise PinVandaagSettingsError(
            gettext(
                "Pin Vandaag is nu niet bereikbaar. Probeer het later opnieuw; "
                "er is niets gewijzigd."
            )
        ) from exc
    settings, _created = TenantPaymentSettings.objects.get_or_create(tenant=tenant)
    had_key = bool(settings.pinvandaag_api_key)
    settings.pinvandaag_api_key = api_key
    settings.pinvandaag_api_key_checked_at = timezone.now()
    settings.save(update_fields=["pinvandaag_api_key", "pinvandaag_api_key_checked_at"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="pinvandaag_sleutel_vervangen" if had_key else "pinvandaag_sleutel_ingesteld",
        target_type="payment_settings",
        target_id=settings.pk,
        target_label="Pin Vandaag-sleutel",
        request=request,
    )
    return settings


def remove_pinvandaag_api_key(
    tenant: Tenant,
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> None:
    """Verwijder de Pin Vandaag-sleutel; kan alleen als er geen terminal meer gekoppeld is.

    Raises:
        PinVandaagSettingsError: geen eigenaar, of er hangt nog een terminal aan.
    """
    if not may_manage_pinvandaag(actor, tenant):
        raise PinVandaagSettingsError(
            gettext("Alleen de eigenaar kan de Pin Vandaag-sleutel wijzigen.")
        )
    has_terminals = (
        MollieTerminal.objects.for_tenant(tenant)
        .filter(provider=MollieTerminal.PROVIDER_PINVANDAAG)
        .exists()
    )
    if has_terminals:
        raise PinVandaagSettingsError(
            gettext("Ontkoppel eerst de Pin Vandaag-terminals voordat je de sleutel verwijdert.")
        )
    settings = TenantPaymentSettings.objects.filter(tenant=tenant).first()
    if settings is None or not settings.pinvandaag_api_key:
        return
    settings.pinvandaag_api_key = ""
    settings.pinvandaag_api_key_checked_at = None
    settings.save(update_fields=["pinvandaag_api_key", "pinvandaag_api_key_checked_at"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="pinvandaag_sleutel_verwijderd",
        target_type="payment_settings",
        target_id=settings.pk,
        target_label="Pin Vandaag-sleutel",
        request=request,
    )


def link_pinvandaag_terminal(
    tenant: Tenant,
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    terminal_id: str,
    label: str,
    location: PickupLocation,
    request: HttpRequest | None = None,
) -> MollieTerminal:
    """Koppel een Pin Vandaag-terminal aan een locatie (PV_7b).

    De eigenaar vult het terminal-ID uit PinPortal in; er gaat geen aanroep naar buiten.

    Waarheids-contract (fail-closed vangnet, ADR-0002 regel 2):
    - Alleen wie de instellingen mag beheren, en alleen met een opgeslagen sleutel.
    - De locatie hoort bij deze bakkerij.
    - Het terminal-ID als tekst, alleen veilige tekens.
    - Een Pin Vandaag-terminal hoort bij één bakkerij; hangt hij al ergens, dan geweigerd
      zonder te zeggen bij wie.

    Raises:
        PinVandaagSettingsError: geweigerd; de tekst zegt waarom.
    """
    if not may_manage_pinvandaag(actor, tenant):
        raise PinVandaagSettingsError(
            gettext("Alleen de eigenaar kan een Pin Vandaag-terminal koppelen of ontkoppelen.")
        )
    settings = TenantPaymentSettings.objects.filter(tenant=tenant).first()
    if settings is None or not settings.pinvandaag_api_key:
        raise PinVandaagSettingsError(
            gettext("Sla eerst een Pin Vandaag-sleutel op voordat je een terminal koppelt.")
        )
    if location.tenant_id != tenant.pk:
        raise PinVandaagSettingsError(gettext("Deze locatie hoort niet bij deze bakkerij."))
    terminal_id = terminal_id.strip()
    if not _TERMINAL_ID.fullmatch(terminal_id):
        raise PinVandaagSettingsError(
            gettext("Het terminal-id mag alleen letters, cijfers, punten en streepjes bevatten.")
        )
    # tenant-unscoped: een Pin Vandaag-terminal mag maar bij één bakkerij horen; dus over alle bakkerijen kijken.
    taken = MollieTerminal.objects.filter(
        provider=MollieTerminal.PROVIDER_PINVANDAAG, mollie_terminal_id=terminal_id
    ).exists()
    if taken:
        logger.warning("pinvandaag_terminal_taken", tenant=tenant.pk)
        raise PinVandaagSettingsError(gettext("Deze Pin Vandaag-terminal is al gekoppeld."))
    try:
        with transaction.atomic():
            terminal = MollieTerminal.objects.create(
                tenant=tenant,
                provider=MollieTerminal.PROVIDER_PINVANDAAG,
                location=location,
                mollie_terminal_id=terminal_id,
                label=label.strip(),
                # Pin Vandaag kent geen testsleutels: elke terminal is echt (het slot
                # PINVANDAAG_LIVE_ALLOWED houdt pinnen tegen tot het mag).
                mode=MollieTerminal.MODE_LIVE,
            )
    except IntegrityError as exc:
        # Tegelijk door een andere bakkerij gekoppeld: de database houdt het tegen.
        raise PinVandaagSettingsError(
            gettext("Deze Pin Vandaag-terminal is al gekoppeld.")
        ) from exc
    log_activity(
        tenant=tenant,
        actor=actor,
        action="pinvandaag_terminal_gekoppeld",
        target_type="mollie_terminal",
        target_id=terminal.pk,
        target_label=terminal.label or terminal_id,
        changes={"locatie": location.name, "terminal_id": terminal_id},
        request=request,
    )
    return terminal


def unlink_pinvandaag_terminal(
    tenant: Tenant,
    terminal_pk: int,
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> None:
    """Ontkoppel een Pin Vandaag-terminal van deze bakkerij; niet zolang er een pin op loopt.

    Raises:
        PinVandaagSettingsError: geen eigenaar, onbekende koppeling, of een levende pin.
    """
    if not may_manage_pinvandaag(actor, tenant):
        raise PinVandaagSettingsError(
            gettext("Alleen de eigenaar kan een Pin Vandaag-terminal koppelen of ontkoppelen.")
        )
    terminal = (
        MollieTerminal.objects.for_tenant(tenant)
        .filter(pk=terminal_pk, provider=MollieTerminal.PROVIDER_PINVANDAAG)
        .first()
    )
    if terminal is None:
        raise PinVandaagSettingsError(gettext("Koppeling niet gevonden."))
    busy = Payment.objects.filter(
        LIVE_PAYMENT_INTENT_Q,
        order__tenant=tenant,
        method=_POS_METHOD,
        metadata__terminal_id=terminal.mollie_terminal_id,
    ).exists()
    if busy:
        raise PinVandaagSettingsError(
            gettext("Er loopt nog een pinbetaling op deze terminal. Wacht tot die klaar is.")
        )
    label, terminal_id = terminal.label or terminal.mollie_terminal_id, terminal.mollie_terminal_id
    terminal.delete()
    log_activity(
        tenant=tenant,
        actor=actor,
        action="pinvandaag_terminal_ontkoppeld",
        target_type="mollie_terminal",
        target_id=terminal_pk,
        target_label=label,
        changes={"terminal_id": terminal_id},
        request=request,
    )
