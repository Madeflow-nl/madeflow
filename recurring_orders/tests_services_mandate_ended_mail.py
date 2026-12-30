"""Bericht bij intrekken en bij vervallen (PLAN_INCASSO_WACHTTOESTAND COMMIT_12).

Wat hier vastligt: precies één mail per machtiging, geen mail zolang de aanvraag
nog voor een andere herhaling doorloopt, geen mail zonder e-mailadres, en de
tekst zegt wat er gebeurd is en dat een nieuwe aanvraag altijd kan.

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
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from orders.models import Order
from payments.models import DirectDebitMandate
from recurring_orders.models import OrderSchedule
from recurring_orders.services.create import stop_schedule
from recurring_orders.services.mandate_switch import (
    send_mandate_ended_mail,
    withdraw_mandate_request,
)

_ENQUEUE = "recurring_orders.services.mandate_switch.enqueue"


def _wachtende_aanvraag(
    tenant: Tenant, customer: Customer, *, dagen_geleden: int = 0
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


class MandateEndedMailTests(FrozenTimeMixin, MadeFlowTestCase):
    """Wat er in de queue komt als een aanvraag eindigt."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "marieke@example.com"
        self.customer.name = "Marieke de Vries"
        self.customer.save(update_fields=["email", "name"])
        self.schedule, self.mandate = _wachtende_aanvraag(self.tenant, self.customer)

    def test_intrekken_levert_precies_een_mail(self) -> None:
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            withdraw_mandate_request(self.schedule, actor=self.user)

        self.assertEqual(mock_enqueue.call_count, 1)
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "recurring_mandate_withdrawn")
        self.assertEqual(kwargs["recipient"], "marieke@example.com")
        self.assertEqual(kwargs["context_ids"], {"mandate_id": self.mandate.pk})

    def test_send_mandate_ended_mail_kiest_de_juiste_mail(self) -> None:
        """Dezelfde functie dekt beide gevallen; de vlag bepaalt de tekst."""
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            send_mandate_ended_mail(self.mandate, vervallen=True)

        self.assertEqual(mock_enqueue.call_args.kwargs["mail_type"], "recurring_mandate_expired")

        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            send_mandate_ended_mail(self.mandate, vervallen=False)

        self.assertEqual(mock_enqueue.call_args.kwargs["mail_type"], "recurring_mandate_withdrawn")

    def test_de_sleutel_hangt_aan_het_mandaat(self) -> None:
        """Een tweede poging levert dezelfde sleutel op, dus nooit twee mails."""
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            withdraw_mandate_request(self.schedule, actor=self.user)

        sleutel = mock_enqueue.call_args.kwargs["idempotency_key"]
        self.assertEqual(sleutel, f"recurring_mandate_withdrawn:{self.mandate.pk}")

    def test_geen_mail_zolang_een_andere_herhaling_nog_wacht(self) -> None:
        """De aanvraag loopt dan gewoon door; er valt niets te melden.

        Eén machtiging dekt alle vaste bestellingen van een klant, dus die
        tweede herhaling heeft geen eigen mandaat-rij.
        """
        tweede_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("8.00"),
        )
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=tweede_order,
            frequency="monthly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate(),
            created_by_tenant=True,
            is_active=False,
            awaiting_confirmation=True,
        )

        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            withdraw_mandate_request(self.schedule, actor=self.user)

        mock_enqueue.assert_not_called()

    def test_klant_zonder_emailadres_levert_geen_mail_en_geen_fout(self) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])

        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            uitkomst = withdraw_mandate_request(self.schedule, actor=self.user)

        mock_enqueue.assert_not_called()
        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_REVOKED)
        self.assertEqual(uitkomst, "revoked")

    def test_vervallen_levert_de_andere_mail(self) -> None:
        self.mandate.invite_sent_at = timezone.now() - timedelta(days=8)
        self.mandate.save(update_fields=["invite_sent_at"])

        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            call_command("expire_mandate_requests", stdout=StringIO())

        self.assertEqual(mock_enqueue.call_count, 1)
        self.assertEqual(mock_enqueue.call_args.kwargs["mail_type"], "recurring_mandate_expired")

    def test_stoppen_van_een_lopende_herhaling_stuurt_geen_intrekmail(self) -> None:
        """Geen machtigingsmail; wel de stopmail (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_06)."""
        self.schedule.is_active = True
        self.schedule.awaiting_confirmation = False
        self.schedule.save(update_fields=["is_active", "awaiting_confirmation"])

        with (
            patch(_ENQUEUE) as mock_enqueue,
            patch("recurring_orders.services.create.enqueue") as mock_stopmail,
            self.captureOnCommitCallbacks(execute=True),
        ):
            stop_schedule(self.schedule, actor_user=self.user)

        mock_enqueue.assert_not_called()
        self.assertEqual(mock_stopmail.call_args.kwargs["mail_type"], "recurring_schedule_stopped")


class MandateEndedRenderTests(MadeFlowTestCase):
    """Wat de klant leest."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "marieke@example.com"
        self.customer.name = "Marieke de Vries"
        self.customer.save(update_fields=["email", "name"])
        _, self.mandate = _wachtende_aanvraag(self.tenant, self.customer)
        self.mandate.status = DirectDebitMandate.STATUS_REVOKED
        self.mandate.save(update_fields=["status"])

    def _render(self, mail_type: str) -> tuple[str, str]:
        from notifications.email_queue._renderers_recurring import (
            render_recurring_mandate_expired,
            render_recurring_mandate_withdrawn,
        )

        renderer = (
            render_recurring_mandate_expired
            if mail_type == "recurring_mandate_expired"
            else render_recurring_mandate_withdrawn
        )
        subject, html, _plain, _from = renderer(self.tenant.pk, {"mandate_id": self.mandate.pk})
        return subject, html

    def test_ingetrokken_mail_zegt_wat_er_gebeurd_is(self) -> None:
        subject, html = self._render("recurring_mandate_withdrawn")

        self.assertIn("ingetrokken", subject)
        self.assertIn("Marieke", html)
        self.assertIn("niets van je rekening afgeschreven", html)
        self.assertIn("Dat kan altijd", html)

    def test_vervallen_mail_legt_uit_waarom(self) -> None:
        subject, html = self._render("recurring_mandate_expired")

        self.assertIn("vervallen", subject)
        self.assertIn("Na een week", html)
        self.assertIn("opnieuw aan", html)

    def test_de_mails_dragen_geen_bevestiglink_meer(self) -> None:
        """Die aanvraag bestaat niet meer; een link ernaartoe zou liegen."""
        for soort in ("recurring_mandate_withdrawn", "recurring_mandate_expired"):
            _subject, html = self._render(soort)
            self.assertNotIn("/herhaling/bevestigen/", html)

    def test_mandaat_van_een_andere_bakkerij_levert_geen_mail(self) -> None:
        from notifications.email_queue._renderers_recurring import (
            render_recurring_mandate_withdrawn,
        )
        from notifications.exceptions import MailgunPermanent

        andere_tenant_id = self.tenant.pk + 999
        with self.assertRaises(MailgunPermanent):
            render_recurring_mandate_withdrawn(andere_tenant_id, {"mandate_id": self.mandate.pk})
