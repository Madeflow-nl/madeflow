"""Trek machtigingsaanvragen in die na zeven dagen niet bevestigd zijn.

Een aanvraag die blijft staan blokkeert elke nieuwe aanvraag voor die klant: er
mag maar één open machtiging per klant zijn (partial unique). Zonder deze taak
kan de bakker dus nooit meer opnieuw beginnen bij iemand die de mail heeft
weggeklikt.

De termijn leest ``invite_sent_at``, dezelfde bron als de geldigheid van de
bevestiglink (``mandate_expires_at``). Zo lopen link en aanvraag altijd samen af:
nooit een dode link met een levende aanvraag eronder, of andersom.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.utils import timezone

from core.logging import get_logger

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Trek onbevestigde machtigingsaanvragen in die ouder zijn dan zeven dagen."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Laat zien wat er zou vervallen, zonder iets te wijzigen.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        # audit: geen gebruikersactie - vervaltermijn verstreken
        from core.utils import get_non_demo_tenants

        dry_run: bool = options["dry_run"]
        for tenant in get_non_demo_tenants():
            try:
                self._per_bakkerij(tenant, dry_run=dry_run)
            except Exception:  # noqa: BLE001 - één bakkerij mag de ronde niet stoppen
                logger.exception("expire_mandate_requests_tenant_failed", tenant_id=tenant.pk)

    def _per_bakkerij(self, tenant: Any, *, dry_run: bool) -> None:
        """Eén bakkerij: welke aanvragen zijn over de datum, en wat doen we ermee."""
        from datetime import timedelta

        from payments.models import DirectDebitMandate
        from recurring_orders.services.mandate_invite import MANDATE_INVITE_MAX_AGE

        grens = timezone.now() - timedelta(seconds=MANDATE_INVITE_MAX_AGE)
        verlopen = (
            DirectDebitMandate.objects.for_tenant(tenant)
            .filter(status=DirectDebitMandate.STATUS_PENDING, invite_sent_at__lt=grens)
            .select_related("customer")
            .order_by("id")
        )
        aantal = verlopen.count()
        if aantal == 0:
            return

        if dry_run:
            self.stdout.write(f"[DRY RUN] [{tenant.name}] {aantal} aanvraag/aanvragen vervallen:")
            for mandate in verlopen:
                self.stdout.write(
                    f"  - {mandate.customer.name} (uitnodiging {mandate.invite_sent_at})"
                )
            return

        ingetrokken = 0
        for mandate in verlopen:
            try:
                self._laat_vervallen(tenant, mandate)
                ingetrokken += 1
            except Exception:  # noqa: BLE001 - één klant mag de ronde niet stoppen
                logger.exception("expire_mandate_request_failed", mandate_id=mandate.pk)

        self.stdout.write(
            self.style.SUCCESS(
                f"[{tenant.name}] {ingetrokken}/{aantal} onbevestigde aanvragen ingetrokken."
            )
        )

    def _laat_vervallen(self, tenant: Any, mandate: Any) -> None:
        """Zet de wachtende herhalingen stop en trek de machtiging in.

        Waarheids-contract: elke herhaling van deze klant die nog wacht wordt
        gestopt langs ``stop_schedule`` (geen tweede stop-pad), en het mandaat
        eindigt hoe dan ook op ``revoked``. Ook als er helemaal geen wachtende
        herhaling meer is: zolang het mandaat op ``pending`` staat blokkeert het
        een nieuwe aanvraag, en dat is precies wat deze taak moet weghalen.
        """
        from payments.models import DirectDebitMandate
        from recurring_orders.models import OrderSchedule
        from recurring_orders.services.create import stop_schedule
        from recurring_orders.services.mandate_switch import (
            REDEN_VERVALLEN,
            send_mandate_ended_mail,
        )

        wachtend = OrderSchedule.objects.filter(
            tenant=tenant,
            customer_id=mandate.customer_id,
            awaiting_confirmation=True,
        ).order_by("pk")
        for schedule in wachtend:
            stop_schedule(schedule, mandaat_reden=REDEN_VERVALLEN)

        mandate.refresh_from_db()
        if mandate.status == DirectDebitMandate.STATUS_PENDING:
            # Geen wachtende herhaling meer die hem intrekt; dan doet deze taak
            # het zelf, inclusief het bericht aan de klant.
            mandate.status = DirectDebitMandate.STATUS_REVOKED
            mandate.save(update_fields=["status", "updated_at"])
            send_mandate_ended_mail(mandate, vervallen=True)

        logger.info(
            "mandate_request_expired",
            mandate_id=mandate.pk,
            tenant_id=tenant.pk,
        )
