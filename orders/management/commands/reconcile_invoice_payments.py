"""Zet achterstallige Mollie-betaallink-betalingen recht (dry-run default).

Aanleiding: de invoice-webhook markeerde betaallink-facturen lange tijd nooit als
betaald (de `status`-bug, zie `PLAN_MOLLIE_FACTUUR_BETAALD.md`). Dit command zoekt
per actieve Moneybird-tenant de facturen die bij Mollie betaald zijn maar in MadeFlow
nog niet, en zet ze alsnog recht via de gedeelde service
`confirm_invoice_paid_from_mollie` - precies dezelfde, one-way en fail-closed,
betaald-logica als de webhook. Geen duplicatie van die logica hier.

Veilig per ontwerp:
- Dry-run is de default; schrijven vereist expliciet `--apply`.
- `--tenant` optioneel: leeg = alle actieve Moneybird-tenants, anders één tenant.
- Twee categorieen, hard gescheiden:
  - HELDER (`is_paid=False` + betaallink): kandidaat om recht te zetten. Dry-run
    rapporteert (incl. een read-only Mollie-`paidAt`-check); `--apply` zet recht.
  - TROEBEL (`is_paid=True` + betaallink + betaling-registratie niet `synced`):
    mogelijk lokaal-gesloten maar nooit naar de boekhouding doorgezet. Wordt NOOIT
    automatisch geboekt - alleen gemeld, zodat de bakker het naast Moneybird legt.
- De daadwerkelijke push naar Moneybird blijft via de bestaande cron
  (`sync_accounting_payments`); dit command zet alleen `is_paid` + de pending-vlag.

Gebruik:
    python manage.py reconcile_invoice_payments
    python manage.py reconcile_invoice_payments --tenant mijn-bakkerij
    python manage.py reconcile_invoice_payments --tenant mijn-bakkerij --apply
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from orders.models import AccountingConfig, Invoice
from orders.services.invoice_payment_confirm import confirm_invoice_paid_from_mollie

if TYPE_CHECKING:
    from collections.abc import Sequence

    from core.models import Tenant

logger = logging.getLogger(__name__)

# Waarschuwing boven elke run: voorkomt dubbele betaling-records bij het rechtzetten
# van oude gevallen (Tripwire dubbel boeken). De bakker moet dit checken vóór --apply.
_HEADER = (
    "Let op: controleer Moneybird's eigen Mollie-koppeling (onboarding-eis #3) en de "
    "bestaande handmatige afletteringen VOOR je --apply draait. Het rechtzetten van een "
    "factuur die al handmatig is afgeletterd kan een dubbel betaling-record geven."
)


def _mollie_paid_at(invoice: Invoice) -> str | None:
    """Read-only: het Mollie `paidAt` van de betaallink, of None.

    Uitsluitend voor dry-run-rapportage (welke kandidaten zijn écht betaald, zodat de
    bakker de lijst naast Moneybird kan leggen). De daadwerkelijke betaald-mutatie loopt
    altijd via `confirm_invoice_paid_from_mollie`, nooit hier. Fail-closed: geen key,
    geen link, of een Mollie/HTTP-fout -> None (verstoort de run niet). Tenant-isolatie:
    uitsluitend `invoice.tenant.mollie_api_key`, nooit de globale `settings.MOLLIE_API_KEY`
    (dan zou een andere Mollie-account gelezen worden), net als de betaalservices.
    """
    api_key = getattr(invoice.tenant, "mollie_api_key", "") or ""
    plink_id = invoice.mollie_payment_link_id
    if not api_key or not plink_id:
        return None
    try:
        from mollie.api.client import Client as MollieClient

        client = MollieClient()
        client.set_api_key(api_key)
        payment_link = client.payment_links.get(plink_id)
        raw = payment_link.get("paidAt")
    except Exception:
        logger.warning(
            "reconcile_mollie_read_failed",
            extra={"invoice_number": invoice.invoice_number},
        )
        return None
    return raw if isinstance(raw, str) else None


class Command(BaseCommand):
    help = "Zet achterstallige Mollie-betaallink-betalingen recht (dry-run default)"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--tenant",
            type=str,
            default="",
            help="Tenant-slug; leeg = alle actieve Moneybird-tenants",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Zet heldere gevallen recht. Zonder deze vlag draait het command dry-run.",
        )

    def handle(self, **options: Any) -> None:
        tenant_slug: str = options["tenant"]
        apply: bool = options["apply"]

        configs = AccountingConfig.objects.filter(
            is_active=True, provider="moneybird"
        ).select_related("tenant")
        if tenant_slug:
            configs = configs.filter(tenant__slug=tenant_slug)
        active = [config for config in configs if config.tenant.accounting_enabled]
        if tenant_slug and not active:
            raise CommandError(f"Geen actieve Moneybird-koppeling voor tenant '{tenant_slug}'")

        self.stdout.write(self.style.WARNING(_HEADER))
        self.stdout.write(f"Modus: {'APPLY (schrijft heldere gevallen)' if apply else 'dry-run'}")

        total_helder = 0
        total_paid = 0
        total_troebel = 0

        for config in active:
            tenant = config.tenant
            helder = self._helder(tenant)
            troebel = self._troebel(tenant)
            total_helder += len(helder)
            total_troebel += len(troebel)

            self.stdout.write(
                f"\nTenant {tenant.slug}: {len(helder)} heldere kandidaten, "
                f"{len(troebel)} troebele gevallen"
            )
            tenant_paid, betaald_bij_mollie = self._report_helder(helder, apply=apply)
            total_paid += tenant_paid
            self._report_troebel(troebel)

            if not apply:
                # Dry-run is het vangnet-pad (nachtelijke cron): de vondst moet de bakker
                # bereiken, niet in de cron- of workerlog blijven staan. Melden verandert niets aan de
                # factuur; rechtzetten blijft de aparte --apply-stap.
                from alerts.services import AlertService

                AlertService.create_or_update_invoice_paid_at_mollie_alert(
                    tenant, invoice_numbers=betaald_bij_mollie
                )
                if betaald_bij_mollie:
                    self.stdout.write(
                        self.style.WARNING(
                            f"  -> melding gezet: {len(betaald_bij_mollie)} factuur/facturen "
                            "bij Mollie betaald maar hier nog open"
                        )
                    )

        suffix = f", {total_paid} op betaald gezet" if apply else ""
        self.stdout.write(
            self.style.SUCCESS(
                f"\nTOTAAL: {total_helder} heldere kandidaten{suffix}, "
                f"{total_troebel} troebele gevallen (alleen gemeld)."
            )
        )

    def _helder(self, tenant: Tenant) -> list[Invoice]:
        """HELDER = onbetaald in MadeFlow + een betaallink om bij Mollie te checken."""
        return list(
            Invoice.objects.filter(
                tenant=tenant, is_paid=False, mollie_payment_link_id__isnull=False
            ).exclude(mollie_payment_link_id="")
        )

    def _troebel(self, tenant: Tenant) -> list[Invoice]:
        """TROEBEL = lokaal betaald + betaallink, maar de betaling staat niet op `synced`."""
        return list(
            Invoice.objects.filter(
                tenant=tenant, is_paid=True, mollie_payment_link_id__isnull=False
            )
            .exclude(mollie_payment_link_id="")
            .exclude(accounting_payment_status="synced")
        )

    def _report_helder(self, invoices: Sequence[Invoice], *, apply: bool) -> tuple[int, list[str]]:
        """Rapporteer (en bij --apply: zet recht) de heldere kandidaten.

        Returnt ``(#betaald, nummers-die-bij-Mollie-al-betaald-zijn)``. Die tweede lijst
        voedt de bakker-alert: in dry-run is dat precies de vondst die anders alleen in
        de cron- of workerlog zou belanden.
        """
        paid = 0
        betaald_bij_mollie: list[str] = []
        for invoice in invoices:
            if apply:
                result = confirm_invoice_paid_from_mollie(invoice)
                if result == "paid":
                    paid += 1
                self.stdout.write(f"  [{result}] {invoice.invoice_number} {invoice.total_incl_vat}")
            else:
                paid_at = _mollie_paid_at(invoice)
                if paid_at:
                    betaald_bij_mollie.append(invoice.invoice_number)
                ext = "ja" if invoice.accounting_external_id else "nee"
                self.stdout.write(
                    f"  [kandidaat] {invoice.invoice_number} {invoice.total_incl_vat} "
                    f"paidAt={'ja' if paid_at else 'nee'} external_id={ext} "
                    f"status={invoice.accounting_payment_status}"
                )
        return paid, betaald_bij_mollie

    def _report_troebel(self, invoices: Sequence[Invoice]) -> None:
        """Meld troebele gevallen; boek ze NOOIT automatisch (Tripwire: handmatig sluiten)."""
        for invoice in invoices:
            self.stdout.write(
                f"  [troebel] {invoice.invoice_number} {invoice.total_incl_vat} "
                f"status={invoice.accounting_payment_status} - mogelijk Mollie-betaald maar niet "
                f"geboekt, check Moneybird"
            )
