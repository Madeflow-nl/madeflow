"""Backoffice settings-tab voor betalingen (COMMIT_12)."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.http import HttpRequest
from django.utils.translation import gettext

from core.services.activity_log import log_activity
from core.views_settings_base import SettingsTabView
from orders.models.location import PickupLocation
from payments.forms import (
    BtcpayNodeKeyForm,
    BtcpaySettingsForm,
    KlantgroepBetaalwijzesForm,
    MollieKeyForm,
    TenantPaymentSettingsForm,
)
from payments.models import MollieTerminal, TenantPaymentSettings
from payments.mollie_oauth import is_mollie_connected
from payments.pinvandaag_client import live_allowed as pinvandaag_live_allowed
from payments.services_betaalwijzes import sla_betaalwijzes_op
from payments.services_mollie_sleutel import MollieSleutelError, sla_mollie_sleutel_op
from products.models import PriceCategory

# Velden die de BTCPay-koppelkaart beheert (koppelen schrijft ze alle vier,
# ontkoppelen wist ze alle vier; er bestaat geen halve staat).
_BTCPAY_FIELDS = (
    "btcpay_server_url",
    "btcpay_store_id",
    "btcpay_api_key",
    "btcpay_webhook_secret",
)

#: De optionele node-sleutel telt NIET mee in ``btcpay_configured`` (de koppeling
#: werkt zonder), maar moet bij ontkoppelen wél mee weg: anders blijft er een
#: sleutel achter die betalingen kan versturen vanaf de node.
_BTCPAY_OPTIONAL_FIELDS = ("btcpay_lightning_api_key",)


def _direct_debit_state(tenant: Any) -> str:
    """Wat de instellingen-card toont: ``off``, ``profile`` of ``ready``.

    Fail-closed, en met precies dezelfde profielcheck als de aanvraag zelf, zodat
    de bakker hier niet "beschikbaar" leest terwijl de knop straks weigert.
    """
    from payments.services_direct_debit import verify_direct_debit_ready

    if not getattr(tenant, "direct_debit_enabled", False):
        return "off"
    if not (getattr(tenant, "mollie_api_key", "") or ""):
        return "profile"
    return "ready" if verify_direct_debit_ready(tenant) else "profile"


class BetalingenSettingsView(SettingsTabView):
    tab_slug = "betalingen"

    def _get_settings(self, request: HttpRequest) -> TenantPaymentSettings:
        tenant = request.tenant  # type: ignore[attr-defined]
        settings, _ = TenantPaymentSettings.objects.get_or_create(tenant=tenant)
        return settings

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]
        settings = self._get_settings(request)
        # Gekoppelde terminals + locaties voor de pinterminal-koppel-sectie. Badges
        # worden server-side uit de lokale DB gerenderd (geen Mollie-call bij openen,
        # zie docs/features/mollie-pinterminal.md); de Mollie-API draait alleen op de
        # expliciete "Zoek mijn terminals"-knop (JSON-discovery, COMMIT_4).
        # Alleen Mollie-terminals: dit is de Mollie-kaart. Een terminal van een andere
        # aanbieder krijgt zijn eigen blok (CCV_7).
        terminals = list(
            MollieTerminal.objects.for_tenant(tenant)
            .filter(provider=MollieTerminal.PROVIDER_MOLLIE)
            .select_related("location")
        )
        sleutel = tenant.mollie_api_key or ""
        return {
            "payment_settings": settings,
            # Kaart "Mollie koppelen": altijd voor de eigenaar (productowner, 29 nov 2026).
            # Alleen de laatste vier tekens en of het een live- of testsleutel is;
            # de sleutel zelf gaat nooit naar de browser.
            # Kaart "Betaalwijzes per klantgroep" (verhuisd van Bestelproces, COMMIT_16b).
            "price_categories": PriceCategory.objects.for_tenant(tenant).select_related(
                "source_category"
            ),
            "mollie_key_set": bool(sleutel),
            "mollie_key_suffix": sleutel[-4:] if sleutel else "",
            "mollie_key_live": sleutel.startswith("live_"),
            # Card alleen bij tenants met een eigen Mollie-betaal-key (besluit 1a):
            # tenants op MadeFlow's gedeelde key hebben geen eigen uitbetalingen.
            "show_mollie_card": bool(tenant.mollie_api_key),
            "mollie_connected": is_mollie_connected(tenant),
            "mollie_oauth_status": settings.mollie_oauth_status,
            "mollie_last_sync_at": settings.mollie_oauth_last_sync_at,
            "mollie_last_error": settings.mollie_oauth_last_error,
            "mollie_has_plak_token": bool(settings.mollie_settlements_token),
            # Pinterminal-koppel-sectie (COMMIT_5): eigen key vereist (fail-closed gate).
            "show_pinterminal": bool(tenant.mollie_api_key),
            "pinterminal_terminals": terminals,
            "pinterminal_locations": list(
                PickupLocation.objects.for_tenant(tenant).values("id", "name")
            ),
            "pinterminal_coupled_ids": [t.mollie_terminal_id for t in terminals],
            # CCV-blok in dezelfde kaart. Alleen of de sleutel er is en wanneer CCV hem
            # aannam; de sleutel zelf gaat nooit naar de browser.
            "ccv_key_set": bool(settings.ccv_api_key),
            "ccv_key_checked_at": settings.ccv_api_key_checked_at,
            "ccv_terminals": list(
                MollieTerminal.objects.for_tenant(tenant)
                .filter(provider=MollieTerminal.PROVIDER_CCV)
                .select_related("location")
            ),
            # Pin Vandaag-blok in dezelfde kaart (PV_7b): zelfde regel, de sleutel gaat nooit
            # naar de browser. Het slot zegt of echt pinnen al mag.
            "pinvandaag_key_set": bool(settings.pinvandaag_api_key),
            "pinvandaag_key_checked_at": settings.pinvandaag_api_key_checked_at,
            "pinvandaag_live_allowed": pinvandaag_live_allowed(),
            "pinvandaag_terminals": list(
                MollieTerminal.objects.for_tenant(tenant)
                .filter(provider=MollieTerminal.PROVIDER_PINVANDAAG)
                .select_related("location")
            ),
            # BTCPay-koppelkaart achter de feature gate (bitcoin_enabled).
            # Secrets worden nooit terug-gerenderd; de card toont alleen de
            # koppel-status (btcpay_configured) + de niet-geheime server-URL.
            "show_btcpay_card": bool(tenant.bitcoin_enabled),
            "btcpay_configured": settings.btcpay_configured,
            "btcpay_server_url": settings.btcpay_server_url,
            # Alleen of hij gezet is, nooit de waarde: secrets gaan niet terug
            # naar de browser.
            "btcpay_node_key_set": bool(settings.btcpay_lightning_api_key),
            # Automatische incasso: alleen tonen. De poort zet MadeFlow aan bij
            # afname; of het Mollie-profiel het kan komt uit dezelfde
            # fail-closed check als de aanvraag zelf (gecachet per uur).
            "direct_debit_state": _direct_debit_state(tenant),
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        # Drie forms op één tab; presence-check op de submit-knopnaam bepaalt de
        # branch (patroon views_settings_google "disconnect").
        if "mollie_key_form" in request.POST:
            return self._mollie_key_save(request)
        if "betaalwijzes_form" in request.POST:
            return self._betaalwijzes_save(request)
        if "btcpay_disconnect" in request.POST:
            return self._btcpay_disconnect(request)
        if "btcpay_form" in request.POST:
            return self._btcpay_save(request)
        if "btcpay_node_key_form" in request.POST:
            return self._btcpay_node_key_save(request)

        tenant = request.tenant  # type: ignore[attr-defined]
        form = TenantPaymentSettingsForm(request.POST, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return "handled"

        settings = self._get_settings(request)
        settings.min_online_payment_amount = form.cleaned_data["min_online_payment_amount"]
        settings.save(update_fields=["min_online_payment_amount", "updated_at"])
        return None

    def _betaalwijzes_save(self, request: HttpRequest) -> str:
        """Betaalwijzes per klantgroep: vinkjes via de form, opslaan in de service."""
        tenant = request.tenant  # type: ignore[attr-defined]
        form = KlantgroepBetaalwijzesForm(request.POST, tenant=tenant)
        form.is_valid()  # alleen vinkjes; een ontbrekend vinkje is "uit"
        sla_betaalwijzes_op(tenant, form.keuzes())
        messages.success(request, gettext("Instellingen opgeslagen"))
        return "handled"

    def _mollie_key_save(self, request: HttpRequest) -> str:
        """Mollie-sleutel invullen of vervangen: vorm via de form, de rest in de service."""
        form = MollieKeyForm(request.POST)
        if not form.is_valid():
            for errs in form.errors.values():
                for err in errs:
                    messages.error(request, str(err))
            return "handled"
        try:
            sla_mollie_sleutel_op(
                request.tenant,  # type: ignore[attr-defined]
                form.cleaned_data["mollie_api_key"],
                actor=request.user,
                request=request,
                logactie="mollie_sleutel_ingesteld",
            )
        except MollieSleutelError as exc:
            messages.error(request, str(exc))
            return "handled"
        messages.success(request, gettext("Mollie is gekoppeld."))
        return "handled"

    def _btcpay_save(self, request: HttpRequest) -> str:
        """Koppel BTCPay: alles-of-niets-form + live key-verificatie (fail-closed)."""
        tenant = request.tenant  # type: ignore[attr-defined]
        form = BtcpaySettingsForm(request.POST, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return "handled"

        settings = self._get_settings(request)
        for field in _BTCPAY_FIELDS:
            setattr(settings, field, form.cleaned_data[field])
        settings.save(update_fields=[*_BTCPAY_FIELDS, "updated_at"])
        log_activity(
            tenant=tenant,
            actor=request.user,
            action="btcpay_connected",
            target_type="payment_settings",
            target_id=settings.pk,
            request=request,
        )
        messages.success(request, gettext("BTCPay-koppeling opgeslagen en geverifieerd."))
        return "handled"

    def _btcpay_node_key_save(self, request: HttpRequest) -> str:
        """Zet of wis de losse node-sleutel op een bestaande koppeling.

        Raakt de vier koppelvelden NIET aan: die blijven staan zoals ze zijn.
        Een lege waarde wist de sleutel (intrekken), en dat is een geldige actie,
        geen fout.
        """
        tenant = request.tenant  # type: ignore[attr-defined]
        form = BtcpayNodeKeyForm(request.POST, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return "handled"

        settings = self._get_settings(request)
        key = str(form.cleaned_data["btcpay_lightning_api_key"] or "")
        settings.btcpay_lightning_api_key = key
        settings.save(update_fields=["btcpay_lightning_api_key", "updated_at"])
        log_activity(
            tenant=tenant,
            actor=request.user,
            action="btcpay_node_key_set" if key else "btcpay_node_key_cleared",
            target_type="payment_settings",
            target_id=settings.pk,
            request=request,
        )
        messages.success(
            request,
            gettext("Node-sleutel opgeslagen.") if key else gettext("Node-sleutel verwijderd."),
        )
        return "handled"

    def _btcpay_disconnect(self, request: HttpRequest) -> str:
        """Ontkoppel BTCPay: wis alle vier velden (geen halve staat)."""
        tenant = request.tenant  # type: ignore[attr-defined]
        settings = self._get_settings(request)
        for field in (*_BTCPAY_FIELDS, *_BTCPAY_OPTIONAL_FIELDS):
            setattr(settings, field, "")
        settings.save(update_fields=[*_BTCPAY_FIELDS, *_BTCPAY_OPTIONAL_FIELDS, "updated_at"])
        log_activity(
            tenant=tenant,
            actor=request.user,
            action="btcpay_disconnected",
            target_type="payment_settings",
            target_id=settings.pk,
            request=request,
        )
        messages.success(request, gettext("BTCPay-koppeling verwijderd."))
        return "handled"
