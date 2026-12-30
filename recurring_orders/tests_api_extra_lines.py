"""API-tests voor de eenmalige extra regel: buitendeur, permissies en de kaartvelden."""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant, TenantStaff
from core.models.audit_log import ActorType
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from products.models import PriceCategory, Product, ProductPrice, VatCategory
from recurring_orders.models import OrderSchedule, ScheduleExtraLine
from recurring_orders.services.extra_lines import add_extra_line

ENDPOINT = "/api/order-schedules/"
_ENQUEUE = "recurring_orders.services.extra_lines.enqueue"


def _make_product(tenant: Tenant, category: PriceCategory, vat: VatCategory, name: str) -> Product:
    product = Product.objects.create(tenant=tenant, name=name, vat_category=vat, is_active=True)
    ProductPrice.objects.create(product=product, category=category, price=Decimal("2.00"))
    return product


class _ExtraLineApiBase(MadeFlowTestCase):
    """Klant met eigen actieve herhaling (template 2x Brood) plus een extra product."""

    def setUp(self) -> None:
        super().setUp()
        self.location, _ = PickupLocation.objects.get_or_create(
            tenant=self.tenant,
            name="Bakkerij",
            defaults={"address": "Teststraat 1, 1234 AB Teststad"},
        )
        self.brood = _make_product(self.tenant, self.price_category, self.vat_laag, "Brood")
        self.croissant = _make_product(self.tenant, self.price_category, self.vat_laag, "Croissant")
        template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
            pickup_location=self.location,
        )
        from orders.models.order_line import OrderLine

        OrderLine.objects.create(
            order=template_order,
            product=self.brood,
            quantity=2,
            unit_price=Decimal("2.00"),
            total_price=Decimal("4.00"),
            total_tax=Decimal("0.33"),
            tax_rate=Decimal("0.0900"),
        )
        from recurring_orders.services import create_schedule

        self.customer_user = User.objects.create_user(username="klantE", password="klantpass")
        TenantStaff.objects.filter(user=self.customer_user).delete()
        CustomerAccount.objects.create(
            user=self.customer_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=False,
        )
        self.schedule.refresh_from_db()
        self.klant_client = Client()
        self.klant_client.login(username="klantE", password="klantpass")

    def _post(self, client: Client, schedule: OrderSchedule, **payload: object) -> Any:
        with patch(_ENQUEUE):
            return client.post(
                f"{ENDPOINT}{schedule.id}/extra-lines/",
                data=json.dumps(payload),
                content_type="application/json",
            )


class AddExtraLineApiTests(_ExtraLineApiBase):
    def test_eigenaar_zet_een_extra_klaar(self) -> None:
        response = self._post(
            self.klant_client, self.schedule, product_id=self.croissant.id, quantity=2
        )

        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(body["product_id"], self.croissant.id)
        self.assertEqual(body["product_name"], "Croissant")
        self.assertEqual(body["quantity"], 2)
        self.assertEqual(body["amount"], "4.36")
        self.assertEqual(ScheduleExtraLine.objects.for_tenant(self.tenant).count(), 1)

    def test_nogmaals_hetzelfde_product_telt_op_in_dezelfde_regel(self) -> None:
        eerste = self._post(
            self.klant_client, self.schedule, product_id=self.croissant.id, quantity=1
        )
        tweede = self._post(
            self.klant_client, self.schedule, product_id=self.croissant.id, quantity=1
        )

        self.assertEqual(tweede.status_code, 201, tweede.content)
        self.assertEqual(eerste.json()["id"], tweede.json()["id"])
        self.assertEqual(tweede.json()["quantity"], 2)
        self.assertEqual(ScheduleExtraLine.objects.for_tenant(self.tenant).count(), 1)

    def test_staff_mag_namens_de_klant(self) -> None:
        response = self._post(self.client, self.schedule, product_id=self.croissant.id, quantity=1)

        self.assertEqual(response.status_code, 201, response.content)
        extra = ScheduleExtraLine.objects.for_tenant(self.tenant).get()
        self.assertEqual(extra.created_by_actor, ActorType.STAFF)

    def test_gast_mag_niet(self) -> None:
        anon = Client()
        response = anon.post(
            f"{ENDPOINT}{self.schedule.id}/extra-lines/",
            data=json.dumps({"product_id": self.croissant.id, "quantity": 1}),
            content_type="application/json",
            HTTP_HOST=self.tenant.domain or "testserver",
        )

        self.assertIn(response.status_code, (401, 403))
        self.assertFalse(ScheduleExtraLine.objects.for_tenant(self.tenant).exists())

    def test_onbekend_product_geeft_400_met_veldfout(self) -> None:
        response = self._post(self.klant_client, self.schedule, product_id=999999, quantity=1)

        self.assertEqual(response.status_code, 400)
        self.assertIn("product_id", response.json())

    def test_inactief_product_geeft_400(self) -> None:
        self.croissant.is_active = False
        self.croissant.save(update_fields=["is_active"])
        response = self._post(
            self.klant_client, self.schedule, product_id=self.croissant.id, quantity=1
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("product_id", response.json())

    def test_aantal_buiten_bereik_geeft_400(self) -> None:
        for quantity in (0, 21):
            response = self._post(
                self.klant_client, self.schedule, product_id=self.croissant.id, quantity=quantity
            )
            self.assertEqual(response.status_code, 400)
            self.assertIn("quantity", response.json())

    def test_gestopte_afspraak_geeft_409(self) -> None:
        self.schedule.is_active = False
        self.schedule.save(update_fields=["is_active"])
        response = self._post(
            self.klant_client, self.schedule, product_id=self.croissant.id, quantity=1
        )
        self.assertEqual(response.status_code, 409)

    def test_volle_dagcap_geeft_400(self) -> None:
        self.croissant.daily_capacity = 1
        self.croissant.save(update_fields=["daily_capacity"])

        response = self._post(
            self.klant_client, self.schedule, product_id=self.croissant.id, quantity=2
        )

        self.assertEqual(response.status_code, 400)


class RemoveExtraLineApiTests(_ExtraLineApiBase):
    def _extra(self) -> ScheduleExtraLine:
        with patch(_ENQUEUE):
            return add_extra_line(
                self.schedule,
                self.croissant,
                1,
                actor_user=self.customer_user,
                actor_type=ActorType.CUSTOMER,
            )

    def test_eigenaar_haalt_zijn_extra_weg(self) -> None:
        extra = self._extra()

        response = self.klant_client.delete(f"{ENDPOINT}{self.schedule.id}/extra-lines/{extra.id}/")

        self.assertEqual(response.status_code, 204, response.content)
        self.assertFalse(ScheduleExtraLine.objects.for_tenant(self.tenant).exists())

    def test_staff_haalt_een_extra_weg_zonder_mail(self) -> None:
        """Weghaalknop in het backoffice-paneel (30 sep 2026): zelfde endpoint, geen mail."""
        from core.models import ActivityLog

        extra = self._extra()

        with patch(_ENQUEUE) as enqueue:
            response = self.client.delete(f"{ENDPOINT}{self.schedule.id}/extra-lines/{extra.id}/")

        self.assertEqual(response.status_code, 204, response.content)
        self.assertFalse(ScheduleExtraLine.objects.for_tenant(self.tenant).exists())
        enqueue.assert_not_called()
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="recurring_extra_removed", actor=self.user
            ).exists()
        )

    def test_extra_van_een_ander_schedule_geeft_404(self) -> None:
        extra = self._extra()
        ander_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 8),
            pickup_location=self.location,
        )
        ander = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=ander_order,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate(),
            created_by_tenant=True,
        )

        response = self.klant_client.delete(f"{ENDPOINT}{ander.id}/extra-lines/{extra.id}/")

        self.assertEqual(response.status_code, 404)
        self.assertTrue(
            ScheduleExtraLine.objects.for_tenant(self.tenant).filter(pk=extra.pk).exists()
        )

    def test_onbekend_extra_id_geeft_404(self) -> None:
        response = self.klant_client.delete(f"{ENDPOINT}{self.schedule.id}/extra-lines/999999/")

        self.assertEqual(response.status_code, 404)

    def test_verbruikte_extra_geeft_409_en_blijft_staan(self) -> None:
        """Hij staat op de bestelling, dus 404 zou liegen. Zie VerbruikteExtraMeldingTests."""
        extra = self._extra()
        run_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            status="processing",
            total=Decimal("12.00"),
        )
        extra.consumed_at = timezone.now()
        extra.consumed_order = run_order
        extra.save(update_fields=["consumed_at", "consumed_order"])

        response = self.klant_client.delete(f"{ENDPOINT}{self.schedule.id}/extra-lines/{extra.id}/")

        self.assertEqual(response.status_code, 409)
        self.assertTrue(
            ScheduleExtraLine.objects.for_tenant(self.tenant).filter(pk=extra.pk).exists()
        )

    def test_gast_mag_niet_verwijderen(self) -> None:
        extra = self._extra()
        anon = Client()

        response = anon.delete(
            f"{ENDPOINT}{self.schedule.id}/extra-lines/{extra.id}/",
            HTTP_HOST=self.tenant.domain or "testserver",
        )

        self.assertIn(response.status_code, (401, 403))
        self.assertTrue(
            ScheduleExtraLine.objects.for_tenant(self.tenant).filter(pk=extra.pk).exists()
        )


class VerbruikteExtraMeldingTests(_ExtraLineApiBase):
    """Een regel die de cron net verwerkte bestaat wel; de melding moet dat zeggen."""

    def _verbruikte_extra(self) -> ScheduleExtraLine:
        with patch(_ENQUEUE):
            extra = add_extra_line(
                self.schedule,
                self.croissant,
                1,
                actor_user=self.customer_user,
                actor_type=ActorType.CUSTOMER,
            )
        run_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            status="processing",
            total=Decimal("12.00"),
        )
        extra.consumed_at = timezone.now()
        extra.consumed_order = run_order
        extra.save(update_fields=["consumed_at", "consumed_order"])
        return extra

    def test_verbruikte_regel_geeft_409_met_uitleg_niet_404(self) -> None:
        extra = self._verbruikte_extra()

        response = self.klant_client.delete(f"{ENDPOINT}{self.schedule.id}/extra-lines/{extra.id}/")

        self.assertEqual(response.status_code, 409, response.content)
        self.assertIn("staat al op de bestelling", response.json()["detail"])
        self.assertIn("Croissant", response.json()["detail"])

    def test_echt_onbekende_regel_blijft_404(self) -> None:
        response = self.klant_client.delete(f"{ENDPOINT}{self.schedule.id}/extra-lines/999999/")

        self.assertEqual(response.status_code, 404)


class ExtraInKlaarstaandeBestellingApiTests(FrozenTimeMixin, _ExtraLineApiBase):
    """FIXED_NOW woensdag 6 mei 2026 12:00; cutoff 18:00 + 2 dagen; order voor vrijdag 8 mei."""

    def setUp(self) -> None:
        super().setUp()
        from orders.models.order_line import OrderLine
        from recurring_orders.models import ScheduleOrderLink

        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 2
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(next_run_date=date(2026, 5, 15))
        self.schedule.refresh_from_db()
        self.klaar = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("4.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 8),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=self.klaar,
            product=self.brood,
            quantity=2,
            unit_price=Decimal("2.00"),
            total_price=Decimal("4.00"),
            total_tax=Decimal("0.33"),
            tax_rate=Decimal("0.0900"),
        )
        ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=self.klaar, run_date=date(2026, 5, 8)
        )

    def test_toevoegen_landt_in_de_bestelling_en_noemt_de_dag(self) -> None:
        response = self._post(
            self.klant_client, self.schedule, product_id=self.croissant.id, quantity=1
        )
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertTrue(body["in_bestelling"])
        self.assertEqual(body["datum"], "2026-05-08")
        self.assertTrue(self.klaar.lines.filter(product=self.croissant).exists())

    def test_weghalen_haalt_de_regel_uit_de_bestelling(self) -> None:
        extra_id = self._post(
            self.klant_client, self.schedule, product_id=self.croissant.id, quantity=1
        ).json()["id"]
        response = self.klant_client.delete(f"{ENDPOINT}{self.schedule.id}/extra-lines/{extra_id}/")
        self.assertEqual(response.status_code, 204, response.content)
        self.assertFalse(self.klaar.lines.filter(product=self.croissant).exists())

    def test_weghalen_na_de_cutoff_geeft_409_en_laat_alles_staan(self) -> None:
        extra_id = self._post(
            self.klant_client, self.schedule, product_id=self.croissant.id, quantity=1
        ).json()["id"]
        na_cutoff = timezone.make_aware(datetime(2026, 5, 6, 18, 1))
        with patch("django.utils.timezone.now", return_value=na_cutoff):
            response = self.klant_client.delete(
                f"{ENDPOINT}{self.schedule.id}/extra-lines/{extra_id}/"
            )
        self.assertEqual(response.status_code, 409, response.content)
        self.assertTrue(self.klaar.lines.filter(product=self.croissant).exists())

    def test_bestelling_die_vastligt_gaat_naar_de_volgende_run(self) -> None:
        Order.objects.filter(pk=self.klaar.pk).update(pickup_date=date(2026, 5, 7))
        response = self._post(
            self.klant_client, self.schedule, product_id=self.croissant.id, quantity=1
        )
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertFalse(body["in_bestelling"])
        self.assertEqual(body["datum"], "2026-05-15")

    def test_extra_van_een_ander_schedule_geeft_404(self) -> None:
        extra_id = self._post(
            self.klant_client, self.schedule, product_id=self.croissant.id, quantity=1
        ).json()["id"]
        ander = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            frequency="weekly",
            start_date=date(2026, 5, 15),
            next_run_date=date(2026, 5, 15),
            created_by_tenant=True,
        )
        response = self.klant_client.delete(f"{ENDPOINT}{ander.id}/extra-lines/{extra_id}/")
        self.assertEqual(response.status_code, 404, response.content)
        self.assertTrue(self.klaar.lines.filter(product=self.croissant).exists())
