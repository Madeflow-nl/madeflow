"""Boekhoudspiegel: een echte bron-dag naast een ander pakket, en met --boek in een testbakkerij.

PLAN_BOEKHOUD_SPIEGEL COMMIT_3. Zonder --boek wordt alleen gelezen en gerekend (geen aanroep naar
een pakket). Met --boek komen de dagomzet en de facturen van die bron-dag als vandaag in de
testbakkerij: de dagomzet boekt de nachtrun, de facturen gaan meteen (zoals "Direct na elke
factuur"), en een incasso-betaling komt mee zodat de ontvangst ook geboekt wordt.

    python manage.py mirror_accounting --dag 2026-11-12            # verslag
    python manage.py mirror_accounting --dag 2026-11-12 --boek     # ook nabootsen
    python manage.py mirror_accounting --tellingen                 # kas-toets van alle tellingen

Met --boek gaan ook de tellingen met die dag als einde van hun periode mee (PLAN_KASLADES 7).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.utils import timezone


class Command(BaseCommand):
    help = "Spiegel een echte bron-dag in een ander pakket (verslag; met --boek ook nabootsen)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--bron", default="hlw", help="Slug van de bron-bakkerij")
        parser.add_argument("--doel", default="snelstart-test", help="Slug van de testbakkerij")
        parser.add_argument("--dag", help="Bron-dag (YYYY-MM-DD)")
        parser.add_argument(
            "--proefdag",
            action="store_true",
            help="Kies de bron-dag uit de proefperiode, boek hem, één keer per dag (cron)",
        )
        parser.add_argument("--boek", action="store_true", help="Ook nabootsen in de testbakkerij")
        parser.add_argument(
            "--tellingen", action="store_true", help="Alleen de kas-toets van de bron (lezen)"
        )

    def handle(self, *args: Any, **options: Any) -> None:
        from core.models import Tenant
        from orders.models import AccountingConfig, DailyRevenue, Invoice
        from orders.services.accounting_mirror import KLOPT, mirror_day

        if options["tellingen"]:
            self._tellingen(Tenant.objects.get(slug=options["bron"]))
            return
        if options["proefdag"]:
            dag = self._proefdag()
            if dag is None:
                return
            options["boek"] = True
        else:
            dag = date.fromisoformat(options["dag"])
        bron = Tenant.objects.get(slug=options["bron"])
        doel = Tenant.objects.get(slug=options["doel"])
        target = AccountingConfig.objects.get(tenant=doel, is_active=True)
        rows = DailyRevenue.objects.filter(tenant=bron, date=dag).order_by("id")
        invoices = Invoice.objects.filter(
            tenant=bron, invoice_date=dag, is_credit_note=False, accounting_sync_status="synced"
        ).order_by("id")
        self.stdout.write(f"Spiegel {bron.slug} {dag} naar {doel.slug} ({target.provider})")
        for row in rows:
            result = mirror_day(target, row)
            extra = "; ".join(result.lines) if result.lines else ""
            self.stdout.write(
                f"  dagomzet {row.pk} ({row.total_incl_vat}): {result.status} {extra}".rstrip()
            )
            if options["boek"] and result.status == KLOPT:
                self._book_day(row, doel)
        for invoice in invoices:
            self.stdout.write(f"  factuur {invoice.invoice_number} ({invoice.total_incl_vat})")
            if options["boek"]:
                self._book_invoice(invoice, doel)
        if options["boek"]:
            self._book_tellingen(bron, doel, dag)

    def _tellingen(self, bron: Any) -> None:
        from orders.services.accounting_mirror_kas import toets_ketting

        uitslag, rest = toets_ketting(bron)
        self.stdout.write(f"Kas-toets {bron.slug}: {len(uitslag)} tellingen")
        for toets in uitslag:
            extra = "; ".join(toets.lines)
            self.stdout.write(f"  telling {toets.telling}: {toets.status} {extra}".rstrip())
        self.stdout.write(f"  over de hele ketting: dagomzet min telling = {rest}")

    def _book_tellingen(self, bron: Any, doel: Any, dag: date) -> None:
        from kassa.models import Kastelling
        from orders.services.accounting_mirror_replay import replay_telling

        for telling in Kastelling.objects.filter(tenant=bron, periode_eind=dag).order_by("pk"):
            kopie = replay_telling(telling, doel)
            self.stdout.write(
                f"  telling {telling.pk} nagebootst als {kopie.pk} (afdracht {kopie.bankafdracht}, "
                f"verschil {kopie.verschil}; boekt de nachtrun)"
            )

    def _proefdag(self) -> date | None:
        """De bron-dag van vandaag; None buiten de periode of als vandaag al gedraaid is."""
        from django.core.cache import cache

        from orders.services.accounting_mirror_replay import proef_day

        today = timezone.localdate()
        dag = proef_day(today)
        if dag is None:
            self.stdout.write("Proefperiode spiegel: vandaag geen dag.")
            return None
        if not cache.add(f"spiegel-proefdag-{today.isoformat()}", 1, timeout=3 * 86400):
            self.stdout.write(f"Proefperiode spiegel: {today} is al gedraaid.")
            return None
        return dag

    def _book_day(self, row: Any, doel: Any) -> None:
        from orders.services.accounting_mirror_replay import replay_day

        kopie = replay_day(row, doel, timezone.localdate())
        self.stdout.write(f"    nagebootst als dagomzet {kopie.pk} (boekt de nachtrun)")

    def _book_invoice(self, invoice: Any, doel: Any) -> None:
        from orders.services.accounting_mirror_replay import replay_invoice
        from orders.services.accounting_sync import sync_invoice

        kopie, verschillen = replay_invoice(invoice, doel)
        sync_invoice(kopie)
        kopie.refresh_from_db()
        self.stdout.write(
            f"    nagebootst als {kopie.invoice_number}: {kopie.accounting_sync_status}"
            + (f"; VERSCHIL {'; '.join(verschillen)}" if verschillen else "")
        )
        self._pay_like_source(invoice, kopie)

    def _pay_like_source(self, invoice: Any, kopie: Any) -> None:
        """Was de bron per incasso of Mollie betaald, dan de kopie ook (ontvangst naar het pakket)."""
        from orders.services.accounting_payment_sync import flag_payment_pending
        from payments.models import Payment

        paid = invoice.payments.filter(status="paid").exclude(mollie_payment_id="").first()
        if not invoice.is_paid or paid is None or not paid.mollie_payment_id:
            return
        payment = Payment.objects.create(
            invoice=kopie,
            intent_tenant_id=kopie.tenant_id,
            status="paid",
            amount=kopie.total_incl_vat,
            method=paid.method,
            mollie_payment_id=f"tr_spiegel{kopie.pk}",
            paid_at=timezone.now(),
        )
        kopie.is_paid, kopie.paid_at = True, payment.paid_at
        kopie.save(update_fields=["is_paid", "paid_at", "updated_at"])
        flag_payment_pending(kopie)
        self.stdout.write(
            f"    betaald zoals de bron ({paid.method}); ontvangst volgt via de betaalsync"
        )
