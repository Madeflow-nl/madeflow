"""API levering/ met scope (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_17).

Basis `_ExtraInOrderBase` (wekelijks 2x Brood vanaf vr 15 mei, klaarstaand vr 8 mei).
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client

from accounts.models import CustomerAccount
from announcements.models import Announcement
from core.models import TenantStaff
from customers.models import Customer
from orders.models import Order
from recurring_orders.models import SOORT_AFWIJKEND, OrderSchedule, ScheduleRunException
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

ENDPOINT = "/api/order-schedules/"


class _KlantApiBase(_ExtraInOrderBase):
    """Klant ingelogd op zijn eigen vaste bestelling."""

    def setUp(self) -> None:
        super().setUp()
        self.klant_user = User.objects.create_user(username="klantscope", password="pw")
        TenantStaff.objects.filter(user=self.klant_user).delete()
        CustomerAccount.objects.filter(customer=self.customer).update(user=self.klant_user)
        self.klant = Client()
        self.klant.login(username="klantscope", password="pw")

    def _post(self, schedule: OrderSchedule, data: dict[str, Any]) -> Any:
        with patch("notifications.email_queue.enqueue.enqueue"):
            return self.klant.post(
                f"{ENDPOINT}{schedule.id}/levering/",
                data=json.dumps(data),
                content_type="application/json",
                HTTP_HOST=self.tenant.domain,
            )


class LeveringScopeApiTests(_KlantApiBase):
    def test_alleen_deze_gepland_maakt_uitzondering(self) -> None:
        response = self._post(
            self.schedule,
            {
                "run_date": "2026-05-22",
                "scope": "alleen_deze",
                "lines": [{"product_id": self.croissant.pk, "quantity": 3}],
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["soort"], "gepland")
        self.assertEqual(
            ScheduleRunException.objects.get(run_date=date(2026, 5, 22)).soort, SOORT_AFWIJKEND
        )

    def test_deze_en_volgende_wijzigt_de_vaste_regels(self) -> None:
        response = self._post(
            self.schedule,
            {
                "run_date": "2026-05-22",
                "scope": "deze_en_volgende",
                "lines": [{"product_id": self.brood.pk, "quantity": 5}],
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["behouden"], ["2026-05-15"])

    def test_scope_ontbreekt_400_nooit_stil_alle_volgende(self) -> None:
        response = self._post(
            self.schedule,
            {"run_date": "2026-05-22", "lines": [{"product_id": self.brood.pk, "quantity": 5}]},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("scope", response.json())
        assert self.schedule.template is not None
        self.assertEqual([r.quantity for r in self.schedule.template.lines.all()], [2])

    def test_run_date_ontbreekt_400(self) -> None:
        response = self._post(self.schedule, {"scope": "alleen_deze", "actie": "overslaan"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("run_date", response.json())

    def test_onbekende_scope_400(self) -> None:
        response = self._post(
            self.schedule, {"run_date": "2026-05-22", "scope": "alles", "actie": "overslaan"}
        )
        self.assertEqual(response.status_code, 400)

    def test_overslaan_met_deze_en_volgende_400(self) -> None:
        response = self._post(
            self.schedule,
            {"run_date": "2026-05-22", "scope": "deze_en_volgende", "actie": "overslaan"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("actie", response.json())

    def test_service_weigering_nette_400_met_klanttekst(self) -> None:
        response = self._post(
            self.schedule, {"run_date": "2026-05-23", "scope": "alleen_deze", "actie": "overslaan"}
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["detail"], "Op die dag is er geen levering van je vaste bestelling."
        )

    def test_andermans_vaste_bestelling_404(self) -> None:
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
        response = self._post(
            andere, {"run_date": "2026-05-22", "scope": "alleen_deze", "actie": "overslaan"}
        )
        self.assertIn(response.status_code, (403, 404))
        self.assertFalse(ScheduleRunException.objects.exists())

    def test_andere_tenant_404(self) -> None:
        andere = OrderSchedule.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            template_order=None,
            frequency="weekly",
            start_date=date(2026, 5, 15),
            next_run_date=date(2026, 5, 15),
            created_by_tenant=True,
        )
        response = self._post(
            andere, {"run_date": "2026-05-22", "scope": "alleen_deze", "actie": "overslaan"}
        )
        self.assertIn(response.status_code, (403, 404))


class LeveringSerializerTests(_ExtraInOrderBase):
    def test_serializer_vorm(self) -> None:
        from recurring_orders.serializers_wijzig import LeveringWijzigSerializer

        goed = LeveringWijzigSerializer(
            data={"run_date": "2026-05-22", "scope": "alleen_deze", "actie": "gewoon"}
        )
        self.assertTrue(goed.is_valid(), goed.errors)
        verleden = LeveringWijzigSerializer(
            data={"run_date": "2026-05-01", "scope": "alleen_deze", "actie": "gewoon"}
        )
        self.assertFalse(verleden.is_valid())
        zonder_regels = LeveringWijzigSerializer(
            data={"run_date": "2026-05-22", "scope": "alleen_deze"}
        )
        self.assertFalse(zonder_regels.is_valid())
        self.assertIn("lines", zonder_regels.errors)


class LeveringAndereDagApiTests(_KlantApiBase):
    """Actie "datum" (PLAN_LEVERING_ANDERE_DAG COMMIT_4)."""

    def _datum(self, run_date: str, nieuwe: Any, **extra: Any) -> Any:
        data = {"run_date": run_date, "scope": "alleen_deze", "actie": "datum"}
        if nieuwe is not None:
            data["nieuwe_datum"] = nieuwe
        with patch("recurring_orders.services.generate.enqueue"):
            return self._post(extra.pop("schedule", self.schedule), {**data, **extra})

    def test_gepland_200_met_nieuwe_dag(self) -> None:
        response = self._datum("2026-05-22", "2026-05-21")
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual((body["soort"], body["nieuwe_datum"]), ("gepland", "2026-05-21"))
        self.assertTrue(Order.objects.filter(pickup_date=date(2026, 5, 21)).exists())

    def test_klaarstaand_200(self) -> None:
        with patch("notifications.services.send_pickup_date_changed"):
            response = self._datum("2026-05-08", "2026-05-12")
        self.assertEqual(response.status_code, 200, response.content)
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.pickup_date, date(2026, 5, 12))

    def test_nieuwe_dag_dicht_400_met_klanttekst(self) -> None:
        Announcement.objects.create(
            tenant=self.tenant,
            title="Dicht",
            body="intern briefje",
            start_date=date(2026, 5, 21),
            end_date=date(2026, 5, 21),
            blocks_orders=True,
            is_active=True,
        )
        response = self._datum("2026-05-22", "2026-05-21")
        self.assertEqual(response.status_code, 400)
        body = response.json()
        self.assertEqual(body["veld"], "nieuwe_datum")
        self.assertIn("zijn we dicht", body["detail"])
        self.assertNotIn("intern briefje", body["detail"])

    def test_vorm_400(self) -> None:
        for nieuwe, veld in (
            (None, "nieuwe_datum"),
            ("volgende week", "nieuwe_datum"),
            ("2026-05-01", "nieuwe_datum"),
            ("2026-05-22", "nieuwe_datum"),
        ):
            with self.subTest(nieuwe=nieuwe):
                response = self._datum("2026-05-22", nieuwe)
                self.assertEqual(response.status_code, 400)
                self.assertIn(veld, response.json())
        response = self._datum("2026-05-22", "2026-05-21", scope="deze_en_volgende")
        self.assertIn("actie", response.json())
        response = self._post(
            self.schedule,
            {
                "run_date": "2026-05-22",
                "scope": "alleen_deze",
                "actie": "overslaan",
                "nieuwe_datum": "2026-05-21",
            },
        )
        self.assertIn("nieuwe_datum", response.json())
        self.assertFalse(Order.objects.filter(pickup_date=date(2026, 5, 21)).exists())

    def test_geen_levering_400_op_run_date(self) -> None:
        response = self._datum("2026-05-23", "2026-05-21")
        self.assertEqual((response.status_code, response.json()["veld"]), (400, "run_date"))

    def test_andermans_en_andere_tenant_404(self) -> None:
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
        vreemd = OrderSchedule.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            template_order=None,
            frequency="weekly",
            start_date=date(2026, 5, 15),
            next_run_date=date(2026, 5, 15),
            created_by_tenant=True,
        )
        for schedule in (andere, vreemd):
            response = self._datum("2026-05-22", "2026-05-21", schedule=schedule)
            self.assertIn(response.status_code, (403, 404))
        self.assertFalse(Order.objects.filter(pickup_date=date(2026, 5, 21)).exists())


class LeveringSamenvoegenApiTests(_KlantApiBase):
    """Losse bestelling op de nieuwe dag: 409-vraag, erbij of apart (COMMIT_8)."""

    def setUp(self) -> None:
        super().setUp()
        self.losse = self._order(date(2026, 5, 21))
        self._regel(self.losse, self.croissant, 1, Decimal("2.00"))

    def _datum(self, **extra: Any) -> Any:
        data = {
            "run_date": "2026-05-22",
            "scope": "alleen_deze",
            "actie": "datum",
            "nieuwe_datum": "2026-05-21",
        }
        with patch("recurring_orders.services.generate.enqueue"):
            return self._post(self.schedule, {**data, **extra})

    def test_zonder_keuze_409_met_de_vraag(self) -> None:
        response = self._datum()
        self.assertEqual(response.status_code, 409, response.content)
        body = response.json()
        self.assertEqual(
            (body["vraag"], body["kan_erbij"], body["order_number"], body["datum"], body["uitleg"]),
            ("samenvoegen", True, self.losse.order_number or "", "2026-05-21", ""),
        )
        self.assertIn("al een bestelling", body["detail"])
        self.assertEqual(Order.objects.filter(pickup_date=date(2026, 5, 21)).count(), 1)

    def test_samenvoegen_200_in_de_losse(self) -> None:
        response = self._datum(samenvoegen=True)
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertTrue(body["samengevoegd"])
        self.assertEqual(body["order_number"], self.losse.order_number or "")
        self.assertEqual(self.losse.lines.count(), 2)

    def test_apart_200_eigen_bestelling(self) -> None:
        response = self._datum(samenvoegen=False)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.json()["samengevoegd"])
        self.assertEqual(Order.objects.filter(pickup_date=date(2026, 5, 21)).count(), 2)

    def test_betaalde_losse_alleen_apart_met_uitleg(self) -> None:
        Order.objects.filter(pk=self.losse.pk).update(payment_method="mollie")
        body = self._datum(samenvoegen=True).json()
        self.assertFalse(body["kan_erbij"])
        self.assertIn("betaald of gefactureerd", body["uitleg"])

    def test_samenvoegen_bij_andere_actie_400(self) -> None:
        response = self._post(
            self.schedule,
            {
                "run_date": "2026-05-22",
                "scope": "alleen_deze",
                "actie": "overslaan",
                "samenvoegen": True,
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("samenvoegen", response.json())
