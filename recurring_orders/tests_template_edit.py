"""Tests voor COMMIT_20: template-regels-edit via mijn-herhalingen.

Dekt service-laag (`update_template_lines`), serializer
(`ScheduleWijzigSerializer`, sinds COMMIT_11 het enige pad), permission
en de @action endpoint op `OrderScheduleViewSet`.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.test import Client
from django.utils import timezone

from accounts.models import CustomerAccount
from announcements.models import Announcement
from core.models.audit_log import ActorType, AuditLog
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import Product, ProductPrice
from recurring_orders.models import OrderSchedule, ScheduleTemplate
from recurring_orders.serializers_wijzig import ScheduleWijzigSerializer
from recurring_orders.services import create_schedule
from recurring_orders.services.template_edit import (
    CapacityExceededError,
    DateInPastError,
    InactiveScheduleError,
    InvalidProductForTemplateError,
    LocationClosedOnDateError,
    NoLocationOnDeliveryScheduleError,
    TenantClosedOnDateError,
    update_next_run_date,
    update_template_lines,
    update_template_location,
)


class _BaseTemplateEditTestCase(MadeFlowTestCase):
    """Gemeenschappelijke fixtures: customer-account, location, products, schedule+template."""

    def setUp(self) -> None:
        super().setUp()
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.client.force_login(self.user)
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij",
            address="Teststraat 1, 1234 AB Teststad",
        )
        self.product_a = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.product_a, category=self.price_category, price=Decimal("5.00")
        )
        self.product_b = Product.objects.create(
            tenant=self.tenant, name="Croissant", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.product_b, category=self.price_category, price=Decimal("2.00")
        )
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
        OrderLine.objects.create(
            order=template_order,
            product=self.product_a,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )
        self.schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=timezone.localdate() + timedelta(days=1),
            created_by_tenant=False,
        )
        self.schedule.refresh_from_db()
        self.template = self.schedule.template
        assert self.template is not None


class WijzigRegelsSerializerTests(_BaseTemplateEditTestCase):
    def test_valid(self) -> None:
        s = ScheduleWijzigSerializer(
            context={"tenant": self.tenant},
            data={"lines": [{"product_id": self.product_a.id, "quantity": 3}]},
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["lines"][0]["quantity"], 3)

    def test_rejects_unit_price(self) -> None:
        """unit_price in payload wordt stilzwijgend genegeerd (niet in validated_data)."""
        s = ScheduleWijzigSerializer(
            context={"tenant": self.tenant},
            data={
                "lines": [{"product_id": self.product_a.id, "quantity": 1, "unit_price": "0.01"}]
            },
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertNotIn("unit_price", s.validated_data["lines"][0])

    def test_invalid_quantity_zero(self) -> None:
        s = ScheduleWijzigSerializer(
            context={"tenant": self.tenant},
            data={"lines": [{"product_id": self.product_a.id, "quantity": 0}]},
        )
        self.assertFalse(s.is_valid())


class UpdateTemplateLinesEndpointTests(_BaseTemplateEditTestCase):
    """Regels wijzigen via `POST /wijzig/` (de losse template-lines verdween in COMMIT_11)."""

    def _url(self, pk: int) -> str:
        return f"/api/order-schedules/{pk}/wijzig/"

    def test_oude_losse_endpoints_bestaan_niet_meer(self) -> None:
        for pad in ("template-lines", "template-location", "next-run", "frequency"):
            r = self.client.post(
                f"/api/order-schedules/{self.schedule.id}/{pad}/",
                data={},
                content_type="application/json",
            )
            self.assertEqual(r.status_code, 404, pad)

    def test_requires_login(self) -> None:
        c = Client()
        r = c.post(
            self._url(self.schedule.id),
            data={"lines": [{"product_id": self.product_a.id, "quantity": 1}]},
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 403)

    def test_other_customer_returns_404_or_403(self) -> None:
        """Andere customer mag deze schedule niet zien (404 via get_queryset-filter)."""
        other_user = User.objects.create_user(username="otherklant", password="x")
        other_customer = Customer.objects.create(
            tenant=self.tenant, name="Andere Klant", email="andere@example.com"
        )
        CustomerAccount.objects.create(
            user=other_user, customer=other_customer, tenant=self.tenant, allows_on_account=True
        )
        c = Client()
        c.login(username="otherklant", password="x")
        r = c.post(
            self._url(self.schedule.id),
            data={"lines": [{"product_id": self.product_a.id, "quantity": 1}]},
            content_type="application/json",
        )
        self.assertIn(r.status_code, (403, 404))

    def test_inactive_schedule_returns_409(self) -> None:
        self.schedule.is_active = False
        self.schedule.save(update_fields=["is_active"])
        r = self.client.post(
            self._url(self.schedule.id),
            data={"lines": [{"product_id": self.product_a.id, "quantity": 1}]},
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 409)

    def test_generated_orders_unchanged_after_template_edit(self) -> None:
        """Al-gegenereerde orders mogen niet meebewegen met template-mutaties."""
        template_order = self.schedule.template_order
        assert template_order is not None
        original_template_order_lines = list(template_order.lines.values("product_id", "quantity"))
        update_template_lines(
            schedule=self.schedule,
            new_lines=[{"product_id": self.product_b.id, "quantity": 7}],
            actor_user=self.user,
            actor_type=ActorType.CUSTOMER,
        )
        template_order.refresh_from_db()
        self.assertEqual(
            list(template_order.lines.values("product_id", "quantity")),
            original_template_order_lines,
        )

    def test_audit_log_with_gfk_target_template(self) -> None:
        update_template_lines(
            schedule=self.schedule,
            new_lines=[{"product_id": self.product_b.id, "quantity": 4}],
            actor_user=self.user,
            actor_type=ActorType.CUSTOMER,
        )
        template = self.template
        assert template is not None
        ct = ContentType.objects.get_for_model(ScheduleTemplate)
        log = AuditLog.objects.filter(
            tenant=self.tenant,
            target_content_type=ct,
            target_id=template.pk,
            action="template_lines_changed",
        ).first()
        assert log is not None
        self.assertEqual(log.actor_type, ActorType.CUSTOMER)
        self.assertEqual(log.actor_user_id, self.user.id)
        self.assertIn("lines", log.field_changes)
        nieuw = log.field_changes["lines"]["new"]
        self.assertEqual(len(nieuw), 1)
        self.assertEqual(
            {k: v for k, v in nieuw[0].items() if k != "id"},
            {"product_id": self.product_b.id, "quantity": 4, "option_ids": [], "custom_text": ""},
        )


class UpdateTemplateLinesServiceFailClosedTests(_BaseTemplateEditTestCase):
    def test_inactive_schedule_raises(self) -> None:
        self.schedule.is_active = False
        self.schedule.save(update_fields=["is_active"])
        with self.assertRaises(InactiveScheduleError):
            update_template_lines(
                schedule=self.schedule,
                new_lines=[{"product_id": self.product_a.id, "quantity": 1}],
            )

    def test_alleen_kassa_en_workshop_weigeren_zoals_de_checkout(self) -> None:
        """POS-4: een nieuw alleen-kassa- of workshopproduct komt er niet bij."""
        for veld in ("hide_from_webshop", "is_boeking"):
            with self.subTest(veld=veld):
                setattr(self.product_b, veld, True)
                self.product_b.save(update_fields=[veld])
                with self.assertRaises(InvalidProductForTemplateError):
                    update_template_lines(
                        schedule=self.schedule,
                        new_lines=[
                            {"product_id": self.product_a.id, "quantity": 2},
                            {"product_id": self.product_b.id, "quantity": 1},
                        ],
                    )
                setattr(self.product_b, veld, False)
                self.product_b.save(update_fields=[veld])
        assert self.template is not None
        self.assertEqual(
            list(self.template.lines.values_list("product_id", flat=True)), [self.product_a.id]
        )


# =====================================================================
# COMMIT_21: next_run_date + template_location
# =====================================================================


class NextRunAndLocationSerializerTests(_BaseTemplateEditTestCase):
    def test_next_run_serializer_valid(self) -> None:
        future = timezone.localdate() + timedelta(days=14)
        s = ScheduleWijzigSerializer(
            data={"pickup_date": future.isoformat()}, context={"tenant": self.tenant}
        )
        self.assertTrue(s.is_valid(), s.errors)

    def test_next_run_serializer_rejects_past(self) -> None:
        past = timezone.localdate() - timedelta(days=1)
        s = ScheduleWijzigSerializer(
            data={"pickup_date": past.isoformat()}, context={"tenant": self.tenant}
        )
        self.assertFalse(s.is_valid())

    def test_template_location_serializer_rejects_other_tenant(self) -> None:
        """Een PickupLocation uit een andere tenant levert serializer-validation-fout (400)."""
        from core.models import Tenant

        other_tenant = Tenant.objects.create(slug="other-tenant", name="Other")
        other_loc = PickupLocation.objects.create(
            tenant=other_tenant, name="Andere bakkerij", address="Elders 1, 0000 AA Stad"
        )
        s = ScheduleWijzigSerializer(
            data={"pickup_location_id": other_loc.id}, context={"tenant": self.tenant}
        )
        self.assertFalse(s.is_valid())


class UpdateNextRunDateTests(_BaseTemplateEditTestCase):
    def test_update_in_past_raises(self) -> None:
        past = timezone.localdate() - timedelta(days=1)
        with self.assertRaises(DateInPastError):
            update_next_run_date(self.schedule, new_date=past, actor_user=self.user)

    def test_update_open_day_check(self) -> None:
        """Locatie alleen open op maandag (iso 1); wijziging naar een zaterdag faalt."""
        self.location.open_days = [1]
        self.location.save(update_fields=["open_days"])
        next_sat = timezone.localdate() + timedelta(
            days=(5 - timezone.localdate().weekday()) % 7 + 7
        )
        if next_sat.weekday() != 5:
            next_sat = next_sat + timedelta(days=(5 - next_sat.weekday()) % 7)
        with self.assertRaises(LocationClosedOnDateError):
            update_next_run_date(self.schedule, new_date=next_sat, actor_user=self.user)

    def test_update_outside_location_period(self) -> None:
        """Locatie met een einddatum: een nieuwe run-datum daarna faalt."""
        new_date = self.schedule.next_run_date + timedelta(days=14)
        self.location.available_until = self.schedule.next_run_date
        self.location.save(update_fields=["available_until"])
        with self.assertRaises(LocationClosedOnDateError):
            update_next_run_date(self.schedule, new_date=new_date, actor_user=self.user)

    def test_update_caps_check(self) -> None:
        """Cap=1, template-line wil 2 → CapacityExceededError."""
        self.product_a.daily_capacity = 1
        self.product_a.save(update_fields=["daily_capacity"])
        future = timezone.localdate() + timedelta(days=14)
        with self.assertRaises(CapacityExceededError):
            update_next_run_date(self.schedule, new_date=future, actor_user=self.user)

    def test_update_audit_log(self) -> None:
        future = timezone.localdate() + timedelta(days=14)
        old_date = self.schedule.next_run_date
        update_next_run_date(
            self.schedule, new_date=future, actor_user=self.user, actor_type=ActorType.CUSTOMER
        )
        ct = ContentType.objects.get_for_model(OrderSchedule)
        log = AuditLog.objects.filter(
            tenant=self.tenant,
            target_content_type=ct,
            target_id=self.schedule.pk,
            action="next_run_date_changed",
        ).first()
        assert log is not None
        self.assertEqual(log.field_changes["next_run_date"]["old"], old_date.isoformat())
        self.assertEqual(log.field_changes["next_run_date"]["new"], future.isoformat())


class UpdateTemplateLocationTests(_BaseTemplateEditTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.other_location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij Centrum",
            address="Plein 2, 5678 CD Teststad",
        )

    def test_open_days_check_on_current_next_run_date(self) -> None:
        """Nieuwe locatie open alleen op een dag die niet overeenkomt met next_run_date."""
        wrong_day = (self.schedule.next_run_date.isoweekday() % 7) + 1
        self.other_location.open_days = [wrong_day]
        self.other_location.save(update_fields=["open_days"])
        with self.assertRaises(LocationClosedOnDateError):
            update_template_location(
                self.schedule, new_location=self.other_location, actor_user=self.user
            )

    def test_caps_check_on_current_next_run_date(self) -> None:
        self.product_a.daily_capacity = 1
        self.product_a.save(update_fields=["daily_capacity"])
        with self.assertRaises(CapacityExceededError):
            update_template_location(
                self.schedule, new_location=self.other_location, actor_user=self.user
            )

    def test_audit_log(self) -> None:
        template = self.template
        assert template is not None
        old_id = template.pickup_location_id
        update_template_location(
            self.schedule,
            new_location=self.other_location,
            actor_user=self.user,
            actor_type=ActorType.CUSTOMER,
        )
        ct = ContentType.objects.get_for_model(ScheduleTemplate)
        log = AuditLog.objects.filter(
            tenant=self.tenant,
            target_content_type=ct,
            target_id=template.pk,
            action="template_location_changed",
        ).first()
        assert log is not None
        self.assertEqual(log.field_changes["pickup_location_id"]["old"], old_id)
        self.assertEqual(log.field_changes["pickup_location_id"]["new"], self.other_location.id)


class BezorgafspraakVerzettenTests(_BaseTemplateEditTestCase):
    """Een bezorgafspraak toetst op de bakkerij, niet op een afhaalpunt.

    De klok staat niet vast in dit bestand; alle datums hieronder zijn expliciet
    afgeleid van `next_run_date`, dus geen weekdag uit de live klok.
    """

    def setUp(self) -> None:
        super().setUp()
        Product.objects.create(
            tenant=self.tenant,
            name="Bezorgkosten",
            vat_category=self.vat_laag,
            is_active=True,
            is_shipping_fee=True,
        )
        assert self.template is not None
        self.template.fulfilment_type = "delivery"
        self.template.pickup_location = None
        self.template.shipping_name = "Restaurant De Lepel"
        self.template.shipping_address_1 = "Keukenstraat 4"
        self.template.shipping_postcode = "1234 AB"
        self.template.shipping_city = "Teststad"
        self.template.save()

    def _sluiting(self, day: date) -> Announcement:
        return Announcement.objects.create(
            tenant=self.tenant,
            title="Sluiting",
            body="Wij zijn gesloten.",
            start_date=day,
            end_date=day,
            blocks_orders=True,
        )

    def test_verzetten_naar_een_open_dag_lukt(self) -> None:
        nieuwe_datum = timezone.localdate() + timedelta(days=14)

        update_next_run_date(self.schedule, new_date=nieuwe_datum, actor_user=self.user)

        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, nieuwe_datum)

    def test_verzetten_naar_een_tenantbreed_gesloten_dag_wordt_geweigerd(self) -> None:
        nieuwe_datum = timezone.localdate() + timedelta(days=14)
        self._sluiting(nieuwe_datum)

        with self.assertRaises(TenantClosedOnDateError):
            update_next_run_date(self.schedule, new_date=nieuwe_datum, actor_user=self.user)

        self.schedule.refresh_from_db()
        self.assertNotEqual(self.schedule.next_run_date, nieuwe_datum)

    def test_sluiting_van_een_afhaalpunt_blokkeert_de_bezorging_niet(self) -> None:
        nieuwe_datum = timezone.localdate() + timedelta(days=14)
        sluiting = self._sluiting(nieuwe_datum)
        sluiting.pickup_locations.add(self.location)

        update_next_run_date(self.schedule, new_date=nieuwe_datum, actor_user=self.user)

        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, nieuwe_datum)

    def test_gesloten_afhaalpunt_raakt_de_bezorgafspraak_niet(self) -> None:
        """De open dagen van het afhaalpunt tellen niet meer mee."""
        self.location.open_days = [1]
        self.location.save(update_fields=["open_days"])
        nieuwe_datum = timezone.localdate() + timedelta(days=14)

        update_next_run_date(self.schedule, new_date=nieuwe_datum, actor_user=self.user)

        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, nieuwe_datum)

    def test_capaciteit_geldt_ook_voor_een_bezorgafspraak(self) -> None:
        self.product_a.daily_capacity = 1
        self.product_a.save(update_fields=["daily_capacity"])

        with self.assertRaises(CapacityExceededError):
            update_next_run_date(
                self.schedule,
                new_date=timezone.localdate() + timedelta(days=14),
                actor_user=self.user,
            )

    def test_datum_in_het_verleden_blijft_geweigerd(self) -> None:
        with self.assertRaises(DateInPastError):
            update_next_run_date(
                self.schedule,
                new_date=timezone.localdate() - timedelta(days=1),
                actor_user=self.user,
            )


class BezorgafspraakHeeftGeenAfhaalpuntTests(_BaseTemplateEditTestCase):
    """Locatie kiezen op een bezorgafspraak wordt in beide lagen geweigerd."""

    def setUp(self) -> None:
        super().setUp()
        assert self.template is not None
        self.template.fulfilment_type = "delivery"
        self.template.pickup_location = None
        self.template.shipping_address_1 = "Keukenstraat 4"
        self.template.shipping_city = "Teststad"
        self.template.save()
        self.andere_locatie = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij Centrum",
            address="Plein 2, 5678 CD Teststad",
        )

    def test_service_weigert_met_een_leesbare_reden(self) -> None:
        with self.assertRaises(NoLocationOnDeliveryScheduleError) as ctx:
            update_template_location(
                self.schedule, new_location=self.andere_locatie, actor_user=self.user
            )
        self.assertIn("geen afhaalpunt te kiezen", str(ctx.exception))

    def test_serializer_weigert_aan_de_voordeur(self) -> None:
        serializer = ScheduleWijzigSerializer(
            data={"pickup_location_id": self.andere_locatie.pk},
            context={"tenant": self.tenant, "schedule": self.schedule},
        )
        self.assertFalse(serializer.is_valid())

    def test_endpoint_geeft_400_en_geen_500(self) -> None:
        client = Client()
        client.force_login(self.user)
        response = client.post(
            f"/api/order-schedules/{self.schedule.pk}/wijzig/",
            data={"pickup_location_id": self.andere_locatie.pk},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
