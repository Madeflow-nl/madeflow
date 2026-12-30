"""Een onbevestigde aanvraag vervalt na zeven dagen (COMMIT_11).

Wat hier vastligt: de termijn leest ``invite_sent_at`` (dus "mail opnieuw
sturen" verzet de klok mee), een dry-run muteert niets, en een fout bij één
bakkerij stopt de ronde voor de andere niet.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order
from payments.models import DirectDebitMandate
from recurring_orders.models import OrderSchedule

COMMAND = "expire_mandate_requests"


def _wachtende_aanvraag(
    tenant: Tenant, customer: Customer, *, dagen_geleden: int
) -> tuple[OrderSchedule, DirectDebitMandate]:
    vandaag = timezone.localdate()
    template_order = Order.objects.create(
        tenant=tenant,
        customer=customer,
        status="processing",
        payment_method="on_account",
        order_date=timezone.now(),
        total=Decimal("8.00"),
    )
    schedule = OrderSchedule.objects.create(
        tenant=tenant,
        customer=customer,
        template_order=template_order,
        frequency="weekly",
        start_date=vandaag,
        next_run_date=vandaag,
        created_by_tenant=True,
        is_active=False,
        awaiting_confirmation=True,
    )
    mandate = DirectDebitMandate.objects.create(
        tenant=tenant,
        customer=customer,
        schedule=schedule,
        status=DirectDebitMandate.STATUS_PENDING,
        invite_sent_at=timezone.now() - timedelta(days=dagen_geleden),
    )
    return schedule, mandate


class ExpireMandateRequestsTests(FrozenTimeMixin, TwoTenantTestCase):
    """De opruimronde: wat vervalt, wat blijft staan."""

    def test_aanvraag_van_acht_dagen_vervalt(self) -> None:
        schedule, mandate = _wachtende_aanvraag(self.tenant, self.customer, dagen_geleden=8)

        call_command(COMMAND, stdout=StringIO())

        schedule.refresh_from_db()
        mandate.refresh_from_db()
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_REVOKED)
        self.assertFalse(schedule.awaiting_confirmation)
        self.assertFalse(schedule.is_active)

    def test_aanvraag_van_zes_dagen_blijft_staan(self) -> None:
        schedule, mandate = _wachtende_aanvraag(self.tenant, self.customer, dagen_geleden=6)

        call_command(COMMAND, stdout=StringIO())

        schedule.refresh_from_db()
        mandate.refresh_from_db()
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_PENDING)
        self.assertTrue(schedule.awaiting_confirmation)

    def test_opnieuw_sturen_verzet_de_klok(self) -> None:
        """De termijn hangt aan de laatst verstuurde uitnodiging, niet aan requested_at.

        Zo lopen de link en de aanvraag altijd samen af.
        """
        schedule, mandate = _wachtende_aanvraag(self.tenant, self.customer, dagen_geleden=10)
        mandate.requested_at = timezone.now() - timedelta(days=10)
        mandate.invite_sent_at = timezone.now() - timedelta(days=1)
        mandate.save(update_fields=["requested_at", "invite_sent_at"])

        call_command(COMMAND, stdout=StringIO())

        mandate.refresh_from_db()
        schedule.refresh_from_db()
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_PENDING)
        self.assertTrue(schedule.awaiting_confirmation)

    def test_geldige_machtiging_blijft_af(self) -> None:
        """Daar hangt een lopende incasso aan."""
        mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_abc",
            invite_sent_at=timezone.now() - timedelta(days=30),
        )

        call_command(COMMAND, stdout=StringIO())

        mandate.refresh_from_db()
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_VALID)

    def test_dry_run_muteert_niets(self) -> None:
        schedule, mandate = _wachtende_aanvraag(self.tenant, self.customer, dagen_geleden=9)
        uit = StringIO()

        call_command(COMMAND, "--dry-run", stdout=uit)

        mandate.refresh_from_db()
        schedule.refresh_from_db()
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_PENDING)
        self.assertTrue(schedule.awaiting_confirmation)
        self.assertIn("DRY RUN", uit.getvalue())
        self.assertIn(self.customer.name, uit.getvalue())

    def test_een_fout_bij_de_ene_bakkerij_stopt_de_andere_niet(self) -> None:
        """Een ronde die halverwege omvalt laat de rest eeuwig geblokkeerd staan."""
        from recurring_orders.services import create as create_module

        _, van_de_ander = _wachtende_aanvraag(
            self.other_tenant, self.other_customer, dagen_geleden=8
        )
        schedule, van_ons = _wachtende_aanvraag(self.tenant, self.customer, dagen_geleden=8)
        echte_stop = create_module.stop_schedule

        def stop_die_bij_de_ander_stukgaat(schedule_arg: object, **kwargs: object) -> object:
            if getattr(schedule_arg, "tenant_id", None) == self.other_tenant.pk:
                raise RuntimeError("iets gaat stuk bij de andere bakkerij")
            return echte_stop(schedule_arg, **kwargs)  # type: ignore[arg-type]

        with patch.object(create_module, "stop_schedule", stop_die_bij_de_ander_stukgaat):
            call_command(COMMAND, stdout=StringIO())

        van_de_ander.refresh_from_db()
        van_ons.refresh_from_db()
        schedule.refresh_from_db()
        self.assertEqual(van_de_ander.status, DirectDebitMandate.STATUS_PENDING)
        self.assertEqual(van_ons.status, DirectDebitMandate.STATUS_REVOKED)
        self.assertFalse(schedule.awaiting_confirmation)

    def test_aanvraag_zonder_wachtende_herhaling_wordt_toch_ingetrokken(self) -> None:
        """Zolang hij op pending staat blokkeert hij een nieuwe aanvraag."""
        schedule, mandate = _wachtende_aanvraag(self.tenant, self.customer, dagen_geleden=8)
        schedule.awaiting_confirmation = False
        schedule.save(update_fields=["awaiting_confirmation"])

        call_command(COMMAND, stdout=StringIO())

        mandate.refresh_from_db()
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_REVOKED)
