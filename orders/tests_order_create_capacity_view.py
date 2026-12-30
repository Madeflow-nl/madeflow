"""View-tests voor de cap-weigering en de bewuste override op order-create.

Aparte file van ``tests_order_create_view.py``: die zat op zijn 1000-regel
size-backstop (ADR-0007), en cap/override is een eigen onderwerp. De gedeelde
setup komt uit ``OrderCreateViewTestBase``.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.urls import reverse

from core.models import ActivityLog, TenantStaff
from orders.models import Order
from orders.services.capacity_error import CapacityError, CapacityProblem
from orders.tests_order_create_view import OrderCreateViewTestBase


class OrderCreateCapacityViewTests(OrderCreateViewTestBase):
    """Cap-botsing op de nieuwe-order-pagina: weigeren, tonen, bewust doorzetten."""

    def test_capacity_refusal_puts_problems_in_context(self) -> None:
        """Cap-weigering re-rendert met capacity_problems voor de Bekijk limieten-knop."""
        self._login()
        self.product.daily_capacity = 1
        self.product.save(update_fields=["daily_capacity"])

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                order_lines_json=json.dumps([{"product_id": self.product.pk, "quantity": 5}])
            ),
        )

        self.assertEqual(response.status_code, 200)  # re-render, geen redirect
        problems = response.context["capacity_problems"]
        self.assertEqual(len(problems), 1)
        self.assertEqual(problems[0].product_id, self.product.pk)
        self.assertEqual(problems[0].requested, 5)
        self.assertEqual(problems[0].available, 1)
        self.assertEqual(problems[0].fulfilment_date, date(2026, 2, 20))
        self.assertContains(response, "Bekijk limieten")
        self.assertFalse(Order.objects.exists())  # muur staat: geen order
        self.assertContains(response, "Toch doorzetten")  # de keuze staat klaar

    def test_bakker_ziet_bij_pot_tekort_de_pot(self) -> None:
        """De klant ziet nooit de pot (str(exc)); de nieuwe-order-pagina wel."""
        self._login()
        probleem = CapacityProblem(
            product_id=self.product.pk,
            product_name="Brood",
            requested=12,
            available=0,
            fulfilment_date=date(2026, 2, 20),
            pool_name="Wit basisdeeg",
            pool_available_kilos=Decimal("10.0"),
            pool_requested_kilos=Decimal("12.0"),
            pool_product_names=("Brood",),
        )
        with patch(
            "orders.views.order_create.create_order_with_capacity_override",
            side_effect=CapacityError([probleem]),
        ):
            response = self.client.post(reverse("orders:create"), self._valid_post_data())
        self.assertContains(response, "Wit basisdeeg - niet genoeg deeg")

    def test_override_modal_is_visible_for_the_cashier_too(self) -> None:
        """Ook de balie mag bewust doorzetten (keuze 25 jul 2026).

        De pagina is al afgeschermd op ROLE_CASHIER en elke overschrijding landt
        met naam in het activity-log, dus doorzetten is zichtbaar wie het deed.
        """
        cashier = User.objects.create_user(username="baliehulp", password="testpass123")
        TenantStaff.objects.create(user=cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        self.client.login(username="baliehulp", password="testpass123")
        self.product.daily_capacity = 1
        self.product.save(update_fields=["daily_capacity"])

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                order_lines_json=json.dumps([{"product_id": self.product.pk, "quantity": 5}])
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Toch doorzetten")

    def test_cashier_override_creates_the_order_and_logs_who_did_it(self) -> None:
        """De balie zet door: order landt boven de cap, met de kassanaam in het log."""
        cashier = User.objects.create_user(username="baliehulp2", password="testpass123")
        TenantStaff.objects.create(user=cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        self.client.login(username="baliehulp2", password="testpass123")
        self.product.daily_capacity = 1
        self.product.save(update_fields=["daily_capacity"])

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                order_lines_json=json.dumps([{"product_id": self.product.pk, "quantity": 5}]),
                allow_capacity_override="on",
            ),
        )

        self.assertEqual(response.status_code, 302)
        entry = ActivityLog.objects.get(tenant=self.tenant, action="capacity_override_used")
        self.assertEqual(entry.actor, cashier)

    def test_capacity_override_creates_the_order_and_logs_it(self) -> None:
        """Tweede POST met de bewuste keuze: order landt boven de cap, met spoor."""
        self._login()
        self.product.daily_capacity = 1
        self.product.save(update_fields=["daily_capacity"])

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                order_lines_json=json.dumps([{"product_id": self.product.pk, "quantity": 5}]),
                allow_capacity_override="on",
            ),
        )

        self.assertEqual(response.status_code, 302)
        order = Order.objects.latest("id")
        line = order.lines.first()
        assert line is not None
        self.assertEqual(line.quantity, 5)

        entry = ActivityLog.objects.get(tenant=self.tenant, action="capacity_override_used")
        self.assertEqual(entry.actor, self.user)
        self.assertEqual(entry.target_id, order.pk)
        self.assertEqual(entry.changes["producten"][0]["gevraagd"], 5)
        self.assertEqual(entry.changes["producten"][0]["beschikbaar"], 1)
