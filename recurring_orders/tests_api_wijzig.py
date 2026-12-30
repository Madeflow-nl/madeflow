"""API-tests: POST /api/order-schedules/<id>/wijzig/ (COMMIT_03).

Rol-drempel uit de checkplan (beslissing 1a): de klant op zijn eigen afspraak, of een
medewerker vanaf employee. Kassa (cashier) krijgt 403. FIXED_NOW woensdag 6 mei 2026.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone

from core.models import ActivityLog, Tenant, TenantStaff
from core.test_base import FrozenTimeMixin
from customers.models import Customer
from orders.models import Order, PickupLocation
from products.models import PriceCategory
from recurring_orders.models import OrderSchedule
from recurring_orders.serializers_wijzig import ScheduleWijzigSerializer
from recurring_orders.tests_api_extra_lines import ENDPOINT, _ExtraLineApiBase


class _WijzigApiBase(FrozenTimeMixin, _ExtraLineApiBase):
    def setUp(self) -> None:
        super().setUp()
        self.winkel = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", address="Markt 1, 1234 AB Teststad"
        )

    def _medewerker(self, rol: str) -> Client:
        user = User.objects.create_user(username=f"staff-{rol}", password="pw")
        TenantStaff.objects.create(user=user, tenant=self.tenant, role=rol)
        client = Client()
        client.force_login(user)
        return client

    def _post(self, client: Client, schedule: OrderSchedule, **payload: object) -> Any:
        return client.post(
            f"{ENDPOINT}{schedule.id}/wijzig/",
            data=json.dumps(payload),
            content_type="application/json",
        )

    def _aantal_brood(self) -> int:
        template = OrderSchedule.objects.get(pk=self.schedule.pk).template
        assert template is not None
        return sum(r.quantity for r in template.lines.filter(product=self.brood))


class WijzigApiRolTests(_WijzigApiBase):
    def test_klant_eigen_afspraak(self) -> None:
        response = self._post(
            self.klant_client, self.schedule, lines=[{"product_id": self.brood.id, "quantity": 3}]
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self._aantal_brood(), 3)
        log = ActivityLog.objects.get(action="recurring_schedule_changed")
        self.assertEqual(log.changes["door"], "klant")

    def test_klant_andermans_afspraak_is_404(self) -> None:
        ander = Customer.objects.create(tenant=self.tenant, name="Ander", email="a@example.com")
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(customer=ander)

        response = self._post(
            self.klant_client, self.schedule, lines=[{"product_id": self.brood.id, "quantity": 3}]
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(self._aantal_brood(), 2)

    def test_medewerker_mag(self) -> None:
        client = self._medewerker(TenantStaff.ROLE_EMPLOYEE)

        response = self._post(client, self.schedule, pickup_location_id=self.winkel.id)

        self.assertEqual(response.status_code, 200, response.content)
        log = ActivityLog.objects.get(action="recurring_schedule_changed")
        self.assertEqual(log.changes, {"onderdelen": ["afhaalpunt"], "door": "medewerker"})

    def test_kassa_krijgt_403(self) -> None:
        client = self._medewerker(TenantStaff.ROLE_CASHIER)

        response = self._post(
            client, self.schedule, lines=[{"product_id": self.brood.id, "quantity": 3}]
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(self._aantal_brood(), 2)

    def test_gast_mag_niet(self) -> None:
        response = self._post(
            Client(), self.schedule, lines=[{"product_id": self.brood.id, "quantity": 3}]
        )
        self.assertIn(response.status_code, (401, 403))


class WijzigApiTenantTests(_WijzigApiBase):
    def setUp(self) -> None:
        super().setUp()
        # Zonder domein: de middleware blijft naar self.tenant routen (tests_api-patroon).
        self.ander = Tenant.objects.create(name="Ander", slug="ander-wijzig", domain="")
        PriceCategory.objects.create(
            tenant=self.ander, slug="retail", name="Retail", display_incl_vat=True
        )

    def test_afspraak_van_andere_bakkerij_is_404(self) -> None:
        klant = Customer.objects.create(tenant=self.ander, name="Elders", email="e@example.com")
        order = Order.objects.create(
            tenant=self.ander,
            customer=klant,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0"),
        )
        vreemd = OrderSchedule.objects.create(
            tenant=self.ander,
            customer=klant,
            template_order=order,
            frequency="weekly",
            start_date=date(2026, 5, 15),
            next_run_date=date(2026, 5, 15),
        )

        response = self._post(self.client, vreemd, lines=[{"product_id": 1, "quantity": 1}])

        self.assertEqual(response.status_code, 404)

    def test_locatie_van_andere_bakkerij_is_400(self) -> None:
        vreemd = PickupLocation.objects.create(
            tenant=self.ander, name="Elders", address="Elders 1, 9999 ZZ Ergens"
        )

        response = self._post(self.client, self.schedule, pickup_location_id=vreemd.id)

        self.assertEqual(response.status_code, 400)
        self.assertIn("pickup_location_id", response.json())


class WijzigApiInvoerTests(_WijzigApiBase):
    def test_ongeldige_invoer_geeft_veldfout(self) -> None:
        response = self._post(self.client, self.schedule, lines=[{"product_id": "x"}])

        self.assertEqual(response.status_code, 400)
        self.assertIn("lines", response.json())

    def test_geen_lege_vaste_bestelling(self) -> None:
        response = self._post(self.client, self.schedule, lines=[])

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self._aantal_brood(), 2)

    def test_409_als_klaarstaande_bestelling_veranderde(self) -> None:
        response = self._post(
            self.klant_client,
            self.schedule,
            klaarstaande_order="RB-ANDERS",
            lines=[{"product_id": self.brood.id, "quantity": 3}],
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(self._aantal_brood(), 2)

    def test_servicefout_noemt_het_veld(self) -> None:
        self.croissant.is_active = False
        self.croissant.save(update_fields=["is_active"])

        response = self._post(
            self.client,
            self.schedule,
            pickup_location_id=self.winkel.id,
            lines=[{"product_id": self.croissant.id, "quantity": 1}],
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["veld"], "lines")
        template = OrderSchedule.objects.get(pk=self.schedule.pk).template
        assert template is not None
        self.assertEqual(template.pickup_location_id, self.location.pk)

    def test_antwoord_bevat_het_verschil(self) -> None:
        nieuwe_datum = self.schedule.next_run_date + timedelta(days=1)
        response = self._post(
            self.client,
            self.schedule,
            pickup_date=nieuwe_datum.isoformat(),
            lines=[{"product_id": self.brood.id, "quantity": 4}],
        )

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        onderdelen = [v["onderdeel"] for v in body["veranderingen"]]
        self.assertEqual(onderdelen, ["regels", "volgende_keer"])
        self.assertEqual(body["veranderingen"][1]["nieuw"], nieuwe_datum.isoformat())
        self.assertIn("klaarstaande", body)

    def test_ritme_in_het_antwoord(self) -> None:
        response = self._post(self.client, self.schedule, ritme={"frequency": "biweekly"})

        self.assertEqual(response.status_code, 200, response.content)
        ritme = response.json()["veranderingen"][0]
        self.assertEqual((ritme["onderdeel"], ritme["nieuw"]["frequency"]), ("ritme", "biweekly"))


class ScheduleWijzigSerializerTests(_WijzigApiBase):
    def _s(self, **data: object) -> ScheduleWijzigSerializer:
        return ScheduleWijzigSerializer(data=data, context={"tenant": self.tenant})

    def test_alles_optioneel(self) -> None:
        s = self._s()
        self.assertTrue(s.is_valid(), s.errors)

    def test_locatie_wordt_object(self) -> None:
        s = self._s(pickup_location_id=self.winkel.id)
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["pickup_location_id"], self.winkel)

    def test_datum_in_verleden(self) -> None:
        s = self._s(pickup_date="2026-05-06")
        self.assertFalse(s.is_valid())
        self.assertIn("pickup_date", s.errors)

    def test_ritme_eigen_weekdagen_zonder_dag(self) -> None:
        s = self._s(ritme={"frequency": "specific_weekdays", "weekday_mask": []})
        self.assertFalse(s.is_valid())
        self.assertIn("ritme", s.errors)
