"""Settings tab view voor de Boekhouding-tab.

Bevat de boekhoud-instellingen die in COMMIT_2 uit de Facturatie-tab zijn
verhuisd: het CSV-boekhoudpakket (``accounting_export_format``), de
boekhoudexport-link en de boekhoudkoppeling (connect-flow). De grootboek-
mapping-editor volgt in COMMIT_3. Auth wordt op de SettingsRouterView
afgehandeld (OWNER-gate), niet hier.
"""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpRequest
from django.utils.translation import gettext

from core.forms import BoekhoudingForm
from core.services.activity_log import log_activity
from core.views_settings_base import SettingsTabView


class BoekhoudingSettingsView(SettingsTabView):
    tab_slug = "boekhouding"

    @staticmethod
    def _is_connected(tenant: Any) -> bool:
        from orders.models import AccountingConfig

        return bool(AccountingConfig.objects.for_tenant(tenant).filter(is_active=True).exists())

    @staticmethod
    def _from_list(accounting_config: Any) -> bool:
        """Verstuurt dit pakket de dagomzet vanaf de boekingenlijst? Dan geldt de keuze voor
        het versturen alleen voor facturen (ADR-0021 regel 4)."""
        from orders.services.accounting_sync import sends_from_list

        return sends_from_list(accounting_config)

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]

        accounting_config = None
        accounting_failed_count = 0
        ledger_opts: list[dict[str, str]] = []
        system_rows: list[dict[str, str]] = []
        # Ook zonder de schakelaar zichtbaar zolang er een koppeling is: anders is de knop
        # Ontkoppelen weg en zit de eigenaar vast in de wizard (proef 3 dec 2026).
        show_connection = tenant.accounting_enabled or self._is_connected(tenant)
        if show_connection:
            from orders.models import FAILED_SYNC_STATUSES, AccountingConfig, Invoice
            from orders.services.accounting_ledger_options import ledger_options

            try:
                accounting_config = tenant.accounting_config
            except AccountingConfig.DoesNotExist:
                pass
            accounting_failed_count = Invoice.objects.filter(
                tenant=tenant, accounting_sync_status__in=FAILED_SYNC_STATUSES
            ).count()

            # Moneybird zonder inrichtkaart: de keuzes staan sinds 10c3 in de wizard (rubrieken
            # ook); hier alleen lijsten verversen en de rekeningen van het oude memoriaal.
            if (
                accounting_config
                and accounting_config.is_active
                and not self._setup_card(accounting_config)
            ):
                ledger_opts = ledger_options(accounting_config)
                # Vaste systeemrekeningen: alleen Moneybird leest deze sleutels nog.
                # SnelStart niet -> geen dode dropdowns (provider-gate hoort hier).
                if accounting_config.provider == "moneybird":
                    system_rows = self._system_rows(accounting_config, tenant)

        return {
            "accounting_config": accounting_config,
            "show_connection": show_connection,
            "accounting_failed_count": accounting_failed_count,
            "exact_divisions": self._exact_divisions(accounting_config),
            "daily_revenue_from_list": self._from_list(accounting_config),
            "setup_card": self._setup_card(accounting_config, request),
            "connection_error": self._connection_error(accounting_config),
            "reconnect_url": self._reconnect_url(accounting_config),
            "snelstart_retry": self._snelstart_retry(accounting_config),
            "ledger_options": ledger_opts,
            "system_ledger_rows": system_rows,
            "disconnect_summary": self._disconnect_summary(accounting_config),
        }

    def _system_rows(self, accounting_config: Any, tenant: Any) -> list[dict[str, str]]:
        """Alleen de rekeningen die het oude memoriaal (dagen van voor 1 okt 2026) nog leest.

        Te betalen btw en de bitcoin-grootboekrekening (10c3b); de rest staat in de wizard.

        Bitcoin-rij alleen voor een bakker die bitcoin aanbiedt; anders een dode dropdown. De
        teksten zijn Nederlandse bron (gettext_noop); vertaal bij het tonen.
        """
        from orders.services.accounting_ledger_options import BITCOIN_LEDGER_KEY, system_ledger_rows

        rows = system_ledger_rows(
            accounting_config,
            include_bitcoin=bool(tenant.bitcoin_enabled),
            provider=accounting_config.provider,
        )
        return [
            {**row, "label": gettext(row["label"]), "hint": gettext(row["hint"])}
            for row in rows
            if row["key"] in ("1600", BITCOIN_LEDGER_KEY)
        ]

    def _disconnect_summary(self, accounting_config: Any) -> Any:
        """Wat de bevestiging bij ontkoppelen noemt (COMMIT_6d); alleen bij een actieve koppeling."""
        from orders.services.accounting_disconnect import pending_summary

        if accounting_config is None or not accounting_config.is_active:
            return None
        return pending_summary(accounting_config.tenant)

    def _setup_card(
        self, accounting_config: Any, request: HttpRequest | None = None
    ) -> dict[str, Any] | None:
        """De stand van de koppeling voor pakketten op de afspraak (ADR-0022), anders None."""
        from orders.services.accounting_setup_card import setup_card

        return setup_card(accounting_config)

    def _snelstart_retry(self, accounting_config: Any) -> bool:
        """Mislukte Create van SnelStart: de knop "Opnieuw proberen" tonen."""
        from orders.services.snelstart_coupling import can_retry

        return bool(accounting_config) and can_retry(accounting_config)

    def _reconnect_url(self, accounting_config: Any) -> str:
        """Waar opnieuw koppelen begint, voor pakketten die via inloggen bij het pakket koppelen."""
        from django.urls import NoReverseMatch, reverse

        provider = str(getattr(accounting_config, "provider", "") or "")
        try:
            return reverse(f"orders:{provider}_oauth_start") if provider else ""
        except NoReverseMatch:
            return ""

    def _connection_error(self, accounting_config: Any) -> str:
        """Een fout van de koppeling zelf (verlopen, geweigerd); niet de melding 'nog inrichten'."""
        error = str(getattr(accounting_config, "last_error", "") or "")
        return "" if error.startswith("MadeFlow boekt nog niets") else error

    def _exact_divisions(self, accounting_config: Any) -> list[dict[str, str]]:
        """Keuzelijst van Exact-administraties zolang er nog gekozen moet worden."""
        from orders.services.exact_connect import pending_division_choices

        return pending_division_choices(accounting_config)

    def handle_post(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = BoekhoudingForm(request.POST, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return None

        # Kasboek en bitcoin-tegenrekening kiest de eigenaar sinds 10c (2 dec 2026) in de wizard;
        # hier alleen nog het boekhoudpakket voor de CSV-export, en alleen als het meekwam.
        if "accounting_export_format" in request.POST:
            tenant.accounting_export_format = form.cleaned_data["accounting_export_format"]

        try:
            tenant.full_clean()
        except ValidationError as e:
            for field, field_errs in e.message_dict.items():
                for err in field_errs:
                    messages.error(request, f"{field}: {err}")
            return None

        tenant.save()

        log_activity(
            tenant=tenant,
            actor=request.user,
            action="settings_updated",
            target_type="tenant",
            target_id=tenant.pk,
            target_label="Tab: boekhouding",
            request=request,
        )
        return None
