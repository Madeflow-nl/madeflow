"""Stopmail "Je vaste bestelling is gestopt" (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_06).

FIXED_NOW woensdag 6 mei 2026 12:00, besteltijd 2 dagen 18:00: de bestelling van
do 7 mei ligt vast (gaat door), die van vr 8 mei is nog te wijzigen (vervalt bij
een klant-stop).
"""

from __future__ import annotations

from datetime import date
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client

from core.models import TenantStaff
from notifications.email_queue._renderers_recurring import render_recurring_schedule_stopped
from recurring_orders.models import OrderSchedule
from recurring_orders.services import stop_schedule
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

_ENQUEUE = "recurring_orders.services.create.enqueue"
ENDPOINT = "/api/order-schedules/"


class _StopBase(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        self.klaar.delete()
        self.customer.email = "klant@example.nl"
        self.customer.name = "Marieke de Vries"
        self.customer.save(update_fields=["email", "name"])

    def _stop(self, **kwargs: Any) -> Any:
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            stop_schedule(self.schedule, actor_user=self.user, **kwargs)
        return mock_enqueue

    def _stopmails(self, mock_enqueue: Any) -> list[Any]:
        return [
            c
            for c in mock_enqueue.call_args_list
            if c.kwargs["mail_type"] == "recurring_schedule_stopped"
        ]

    def _html(self) -> str:
        subject, html, _plain, _from = render_recurring_schedule_stopped(
            self.tenant.id, {"schedule_id": self.schedule.id}
        )
        self.assertEqual(subject, "Je vaste bestelling is gestopt")
        return " ".join(html.split())


class StopmailTests(_StopBase):
    def test_klant_stop_noemt_wat_nog_doorgaat(self) -> None:
        vast = self._klaarstaand(date(2026, 5, 7))
        self._klaarstaand(date(2026, 5, 8))
        mock_enqueue = self._stop(annuleer_klaarstaande=True)
        self.assertEqual(len(self._stopmails(mock_enqueue)), 1)
        html = self._html()
        self.assertIn(f"Je bestelling van do 7 mei gaat nog door ({vast.order_number}).", html)
        self.assertNotIn("vr 8 mei", html)
        self.assertIn("Er komen geen nieuwe bestellingen meer.", html)

    def test_stop_zonder_klaarstaande_noemt_niets(self) -> None:
        mock_enqueue = self._stop()
        self.assertEqual(len(self._stopmails(mock_enqueue)), 1)
        html = self._html()
        self.assertNotIn("gaat nog door", html)

    def test_stop_door_de_bakker_stuurt_de_mail_ook(self) -> None:
        self._klaarstaand(date(2026, 5, 8))
        mock_enqueue = self._stop(annuleer_klaarstaande=False)
        mails = self._stopmails(mock_enqueue)
        self.assertEqual(len(mails), 1)
        self.assertEqual(mails[0].kwargs["recipient"], "klant@example.nl")
        self.assertEqual(
            mails[0].kwargs["idempotency_key"], f"recurring-schedule-stopped:{self.schedule.id}"
        )
        self.assertIn("Je bestelling van vr 8 mei gaat nog door", self._html())

    def test_wachtende_aanvraag_krijgt_alleen_de_intrekmail(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            is_active=False, awaiting_confirmation=True
        )
        self.schedule.refresh_from_db()
        with patch("recurring_orders.services.mandate_switch.withdraw_mandate_request"):
            mock_enqueue = self._stop()
        self.assertEqual(self._stopmails(mock_enqueue), [])

    def test_mail_wordt_binnen_de_stoptransactie_klaargezet(self) -> None:
        """Koude blik 4 okt (B): buiten een transactie ging de mail weg vóór het annuleren.

        In een TestCase loopt alles al in een transactie, dus de volgorde zelf is hier
        niet te zien; wel of de mail binnen het atomic-blok van de stop wordt
        klaargezet. Alleen dan wacht `on_commit` tot ook het annuleren gedaan is.
        """
        from django.db import connection

        from recurring_orders.services import create

        diepte_test = len(connection.atomic_blocks)
        diepte_bij_mail: list[int] = []
        echte = create._enqueue_schedule_stopped

        def meet(schedule: OrderSchedule) -> None:
            diepte_bij_mail.append(len(connection.atomic_blocks))
            echte(schedule)

        self._klaarstaand(date(2026, 5, 8))
        with patch.object(create, "_enqueue_schedule_stopped", meet):
            self._stop(annuleer_klaarstaande=True)
        self.assertEqual(diepte_bij_mail, [diepte_test + 1])
        self.assertNotIn("vr 8 mei", self._html())

    def test_zonder_mailadres_geen_mail(self) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        self.assertEqual(self._stopmails(self._stop()), [])


class StopApiToegangTests(_StopBase):
    def setUp(self) -> None:
        super().setUp()
        self.klant_user = User.objects.create_user(username="klantstop", password="pw")
        TenantStaff.objects.filter(user=self.klant_user).delete()
        from accounts.models import CustomerAccount

        CustomerAccount.objects.filter(customer=self.customer).update(user=self.klant_user)
        self.klant = Client()
        self.klant.login(username="klantstop", password="pw")

    def _post_stop(self, schedule: OrderSchedule) -> int:
        with patch(_ENQUEUE):
            return self.klant.post(
                f"{ENDPOINT}{schedule.id}/stop/", HTTP_HOST=self.tenant.domain
            ).status_code

    def test_andermans_vaste_bestelling_onbereikbaar(self) -> None:
        from customers.models import Customer

        ander = Customer.objects.create(tenant=self.tenant, name="Ander", email="a@x.nl")
        andere = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=ander,
            template_order=self.schedule.template_order,
            frequency="weekly",
            start_date=date(2026, 5, 15),
            next_run_date=date(2026, 5, 15),
            created_by_tenant=True,
        )
        self.assertIn(self._post_stop(andere), (403, 404))
        andere.refresh_from_db()
        self.assertTrue(andere.is_active)

    def test_andere_tenant_onbereikbaar(self) -> None:
        andere = OrderSchedule.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            template_order=None,
            frequency="weekly",
            start_date=date(2026, 5, 15),
            next_run_date=date(2026, 5, 15),
            created_by_tenant=True,
        )
        self.assertIn(self._post_stop(andere), (403, 404))
        andere.refresh_from_db()
        self.assertTrue(andere.is_active)
