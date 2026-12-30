"""Taalwijziging van een vaste bestelling geldt alleen voor toekomstige leveringen (COMMIT_59).

Een expliciete taalkeuze van de klant zet de lopende afspraken om; bestaande bestellingen,
gestopte afspraken en afspraken van anderen blijven zoals ze zijn. Een generatorrun met een
eerder ingelezen afspraak maakt een bestelling in de oude taal en zet de wijziging niet terug.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.http import HttpRequest
from django.test import RequestFactory

from core.models import ActivityLog, Tenant
from core.services.language_preference import set_language_preference
from customers.models import Customer
from recurring_orders.models import OrderSchedule
from recurring_orders.services import generate_due_order
from recurring_orders.services.language_preference import wijzig_toekomstige_taal
from recurring_orders.tests_closure_skip import SVC_ENQUEUE
from recurring_orders.tests_services_generate_extra import RUN_DATE, _GenerateExtraBase


@patch(SVC_ENQUEUE, MagicMock())
class ScheduleLanguageChangeTests(_GenerateExtraBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])

    def language(self) -> str:
        return str(OrderSchedule.objects.get(pk=self.schedule.pk).language)

    def test_change_applies_to_future_orders_only_and_is_logged(self) -> None:
        eerdere = generate_due_order(self.schedule)
        assert eerdere is not None
        self.assertEqual(eerdere.language, "nl")
        ids = wijzig_toekomstige_taal(
            tenant=self.tenant, customer=self.customer, language="fr", actor=self.user
        )
        self.assertEqual(ids, [self.schedule.pk])
        self.assertEqual(self.language(), "fr")
        eerdere.refresh_from_db()
        self.assertEqual(eerdere.language, "nl")
        log = ActivityLog.objects.get(action="vaste_bestelling_taal_gewijzigd")
        self.assertEqual(log.changes["language"], {"old": "nl", "new": "fr"})
        self.schedule.refresh_from_db()
        self.schedule.next_run_date = RUN_DATE.replace(day=RUN_DATE.day + 7)
        self.schedule.save(update_fields=["next_run_date"])
        volgende = generate_due_order(self.schedule)
        assert volgende is not None
        self.assertEqual(volgende.language, "fr")

    def test_stale_generator_run_keeps_old_language_and_never_undoes_change(self) -> None:
        verouderd = OrderSchedule.objects.get(pk=self.schedule.pk)
        wijzig_toekomstige_taal(
            tenant=self.tenant, customer=self.customer, language="de", actor=self.user
        )
        order = generate_due_order(verouderd)
        assert order is not None
        self.assertEqual(order.language, "nl")
        self.assertEqual(self.language(), "de")

    def test_unreleased_language_foreign_customer_and_stopped_schedule_are_untouched(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save(update_fields=["language_pack"])
        with self.assertRaises(ValueError):
            wijzig_toekomstige_taal(
                tenant=self.tenant, customer=self.customer, language="fr", actor=self.user
            )
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        elders = Tenant.objects.create(name="Elders", slug="elders-taal", domain="elders-taal.nl")
        vreemde = Customer(tenant=elders, name="Elders")
        with self.assertRaises(ValueError):
            wijzig_toekomstige_taal(
                tenant=self.tenant, customer=vreemde, language="fr", actor=self.user
            )
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(is_active=False)
        ids = wijzig_toekomstige_taal(
            tenant=self.tenant, customer=self.customer, language="fr", actor=self.user
        )
        self.assertEqual(ids, [])
        self.assertEqual(self.language(), "nl")
        self.assertFalse(ActivityLog.objects.filter(action="vaste_bestelling_taal_gewijzigd"))

    def test_customer_preference_choice_in_shop_moves_running_schedules(self) -> None:
        request: HttpRequest = RequestFactory().post("/taal/")
        self.client.force_login(self.user)
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.urlconf = "shop.urls"  # type: ignore[attr-defined]
        request.user = self.user
        request.session = self.client.session
        set_language_preference(request=request, language="en")
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.language_preference, "en")
        self.assertEqual(self.language(), "en")
