"""De kaartvelden op de herhalingen-lijst: extra's, bedrag en de afhaaldag."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.models.audit_log import ActorType
from orders.models import Order
from recurring_orders.models import OrderSchedule, ScheduleExtraLine
from recurring_orders.services.extra_lines import add_extra_line
from recurring_orders.tests_api_extra_lines import (
    _ENQUEUE,
    ENDPOINT,
    _ExtraLineApiBase,
)


class KaartVeldenTests(_ExtraLineApiBase):
    """De lijst levert de extra's, het extra-bedrag en de afhaaldag mee."""

    def test_lijst_bevat_extra_velden(self) -> None:
        with patch(_ENQUEUE):
            add_extra_line(
                self.schedule,
                self.croissant,
                2,
                actor_user=self.customer_user,
                actor_type=ActorType.CUSTOMER,
            )

        response = self.klant_client.get(ENDPOINT)

        self.assertEqual(response.status_code, 200)
        body = response.json()[0]
        self.assertEqual(len(body["extra_lines"]), 1)
        self.assertEqual(body["extra_lines"][0]["product_name"], "Croissant")
        self.assertEqual(body["extra_amount"], "4.36")
        self.assertEqual(body["extra_gaat_mee_met"], self.schedule.next_run_date.isoformat())

    def test_zonder_extra_is_het_bedrag_nul_en_de_lijst_leeg(self) -> None:
        response = self.klant_client.get(ENDPOINT)

        body = response.json()[0]
        self.assertEqual(body["extra_lines"], [])
        self.assertEqual(body["extra_amount"], "0.00")

    def test_verbruikte_extra_valt_uit_de_kaart(self) -> None:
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

        body = self.klant_client.get(ENDPOINT).json()[0]

        self.assertEqual(body["extra_lines"], [])
        self.assertEqual(body["extra_amount"], "0.00")

    def test_extra_kaart_blijft_binnen_het_query_budget(self) -> None:
        """Een tweede kaart met een extra kost hooguit drie queries erbij.

        De extra's zelf komen uit de prefetch en de klantgegevens uit de cache;
        wat overblijft is de prijs van het extra product (twee lookups) en de
        vraag of de bestelling van de volgende run al bestaat (een lookup).
        """
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with patch(_ENQUEUE):
            add_extra_line(
                self.schedule,
                self.croissant,
                1,
                actor_user=self.customer_user,
                actor_type=ActorType.CUSTOMER,
            )
        with CaptureQueriesContext(connection) as eerste:
            self.klant_client.get(ENDPOINT)

        tweede_schedule = self._tweede_schedule_met_extra()

        with CaptureQueriesContext(connection) as tweede:
            body = self.klant_client.get(ENDPOINT).json()

        self.assertEqual(len(body), 2)
        self.assertLessEqual(
            len(tweede.captured_queries) - len(eerste.captured_queries),
            3,
            f"eerste: {len(eerste.captured_queries)}, tweede: {len(tweede.captured_queries)}",
        )
        self.assertEqual(tweede_schedule.extra_lines.count(), 1)

    def _tweede_schedule_met_extra(self) -> OrderSchedule:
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
            start_date=timezone.localdate() + timedelta(days=4),
            next_run_date=timezone.localdate() + timedelta(days=4),
            created_by_tenant=True,
        )
        ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=ander,
            product=self.brood,
            quantity=1,
            created_by_actor=ActorType.CUSTOMER,
        )
        return ander
