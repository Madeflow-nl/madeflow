"""Backoffice-pad tests voor `api_update_order_lines`.

Tests de classic Django view in `orders.views.order_api` (URL
`orders:api_update_lines`). Geen DRF: gewone JSON-body via `Client.post`.

Focus van dit bestand: het completed on_account-venster (KRS-2026-0119).
Zie `docs/features/completed-onaccount-edit.md`.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from core.models.audit_log import ActorType, AuditLog
from core.test_base import MadeFlowTestCase
from orders.models import Invoice, Order, OrderLine, PickupLocation
from orders.services.capacity_error import CapacityError, CapacityProblem
from products.models import Product, ProductPrice


class BackofficeApiUpdateLinesCapacityProblemsTests(MadeFlowTestCase):
    """Cap-weigering op lines/update levert capacity_problems in de 400-JSON."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", is_active=True
        )
        self.pickup_date = timezone.localdate() + timedelta(days=1)
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR002",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=5,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=self.pickup_date,
            pickup_location=self.location,
            total=Decimal("3.50"),
        )
        self.line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("3.50"),
            total_price=Decimal("3.50"),
            total_tax=Decimal("0.29"),
            tax_rate=Decimal("0.0900"),
        )
        self.url = reverse("orders:api_update_lines", args=[self.order.id])

    def test_capacity_refusal_includes_problems(self) -> None:
        payload = {"updates": [{"line_id": self.line.id, "quantity": 9, "price": 3.50}]}
        response = self.client.post(
            self.url, data=json.dumps(payload), content_type="application/json"
        )
        self.assertEqual(response.status_code, 400, response.content)
        data = response.json()
        self.assertIn("Wijziging niet mogelijk", data["error"])
        problems = data["capacity_problems"]
        self.assertEqual(len(problems), 1)
        self.assertEqual(problems[0]["product_id"], self.product.pk)
        self.assertEqual(problems[0]["product_name"], "Brood")
        self.assertEqual(problems[0]["requested"], 9)
        self.assertEqual(problems[0]["available"], 5)
        self.assertEqual(problems[0]["fulfilment_date"], self.pickup_date.isoformat())

    def _pot_weigering(self) -> CapacityError:
        probleem = CapacityProblem(
            product_id=self.product.pk,
            product_name="Brood",
            requested=12,
            available=0,
            fulfilment_date=self.pickup_date,
            pool_name="Wit basisdeeg",
            pool_available_kilos=Decimal("10.0"),
            pool_requested_kilos=Decimal("12.0"),
            pool_product_names=("Brood",),
        )
        return CapacityError([probleem])

    def test_bakker_ziet_bij_pot_tekort_de_pot(self) -> None:
        """De klant ziet nooit de pot, de bakker in de backoffice juist wel."""
        payload = {"updates": [{"line_id": self.line.id, "quantity": 9, "price": 3.50}]}
        with patch(
            "orders.views.order_api.OrderEditService.update_order_lines",
            side_effect=self._pot_weigering(),
        ):
            response = self.client.post(
                self.url, data=json.dumps(payload), content_type="application/json"
            )
        self.assertIn("Wit basisdeeg - niet genoeg deeg", response.json()["error"])

    def test_regel_toevoegen_toont_de_bakker_de_pot(self) -> None:
        url = reverse("orders:api_add_line", args=[self.order.id])
        with patch(
            "orders.views.order_api.OrderEditService.add_order_line",
            side_effect=self._pot_weigering(),
        ):
            response = self.client.post(
                url,
                data=json.dumps({"product_id": self.product.pk, "quantity": 9}),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("Wit basisdeeg - niet genoeg deeg", response.json()["error"])

    def test_pot_tekort_bij_toevoegen_is_herkenbaar_als_capaciteit(self) -> None:
        """De JS opent 'Toch doorzetten' op de vlag, niet op woorden in de zin."""
        url = reverse("orders:api_add_line", args=[self.order.id])
        with patch(
            "orders.views.order_api.OrderEditService.add_order_line",
            side_effect=self._pot_weigering(),
        ):
            response = self.client.post(
                url,
                data=json.dumps({"product_id": self.product.pk, "quantity": 9}),
                content_type="application/json",
            )
        data = response.json()
        self.assertIs(data["capacity"], True)
        self.assertEqual(data["capacity_problems"][0]["product_name"], "Brood")

    def test_pot_tekort_bij_opslaan_is_herkenbaar_als_capaciteit(self) -> None:
        payload = {"updates": [{"line_id": self.line.id, "quantity": 9, "price": 3.50}]}
        with patch(
            "orders.views.order_api.OrderEditService.update_order_lines",
            side_effect=self._pot_weigering(),
        ):
            response = self.client.post(
                self.url, data=json.dumps(payload), content_type="application/json"
            )
        self.assertIs(response.json()["capacity"], True)

    def test_gewone_fout_bij_toevoegen_is_geen_capaciteit(self) -> None:
        url = reverse("orders:api_add_line", args=[self.order.id])
        with patch(
            "orders.views.order_api.OrderEditService.add_order_line",
            side_effect=ValueError("Product niet beschikbaar in deze prijsgroep"),
        ):
            response = self.client.post(
                url,
                data=json.dumps({"product_id": self.product.pk, "quantity": 1}),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertNotIn("capacity", response.json())

    def test_non_capacity_error_has_no_problems_key(self) -> None:
        """Een gewone validatiefout krijgt geen capacity_problems (geen ruis)."""
        payload = {"updates": [{"line_id": 999999, "quantity": 1, "price": 3.50}]}
        response = self.client.post(
            self.url, data=json.dumps(payload), content_type="application/json"
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertNotIn("capacity_problems", response.json())


class BackofficeApiLinesUitvoerderTests(MadeFlowTestCase):
    """Regelwijzigingen uit de backoffice landen in de audit met de ingelogde medewerker."""

    def setUp(self) -> None:
        super().setUp()
        location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR003",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=100,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate() + timedelta(days=1),
            pickup_location=location,
            total=Decimal("3.50"),
        )
        self.line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("3.21"),
            total_price=Decimal("3.21"),
            total_tax=Decimal("0.29"),
            tax_rate=Decimal("0.0900"),
        )

    def test_regel_toevoegen_noemt_de_medewerker(self) -> None:
        response = self.client.post(
            reverse("orders:api_add_line", args=[self.order.id]),
            data=json.dumps({"product_id": self.product.pk, "quantity": 2}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        log = AuditLog.objects.filter(tenant=self.tenant, action="line_added").latest("id")
        self.assertEqual(log.actor_user, self.user)
        self.assertEqual(log.actor_type, ActorType.STAFF)

    def test_aantal_wijzigen_noemt_de_medewerker(self) -> None:
        payload = {"updates": [{"line_id": self.line.id, "quantity": 3, "price": 3.50}]}
        response = self.client.post(
            reverse("orders:api_update_lines", args=[self.order.id]),
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        log = AuditLog.objects.filter(tenant=self.tenant).latest("id")
        self.assertEqual(log.actor_user, self.user)
        self.assertEqual(log.actor_type, ActorType.STAFF)


class BackofficeApiUpdateLinesCompletedOnAccountTests(MadeFlowTestCase):
    """POST /orders/<id>/lines/update/ op completed on_account zonder factuur."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=100,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            pickup_date=timezone.localdate() - timedelta(days=1),
            pickup_location=self.location,
            total=Decimal("3.50"),
        )
        self.line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("3.21"),
            total_price=Decimal("3.21"),
            total_tax=Decimal("0.29"),
            tax_rate=Decimal("0.0900"),
        )
        self.url = reverse("orders:api_update_lines", args=[self.order.id])

    def _make_invoice(self) -> Invoice:
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-9200",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("3.21"),
            total_vat=Decimal("0.29"),
            total_incl_vat=Decimal("3.50"),
        )

    def test_api_update_order_lines_succeeds_for_completed_on_account_without_invoice(self) -> None:
        """Happy-path: bakker corrigeert prijs op completed-order zonder factuur."""
        payload = {
            "updates": [
                {"line_id": self.line.id, "quantity": 1, "price": 3.50},
            ]
        }
        response = self.client.post(
            self.url, data=json.dumps(payload), content_type="application/json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.line.refresh_from_db()
        self.assertEqual(self.line.quantity, 1)

    def test_api_update_order_lines_rejects_completed_on_account_with_invoice(self) -> None:
        """Reject-path: factuur gekoppeld -> 400, geen wijziging."""
        self.order.invoice = self._make_invoice()
        self.order.save(update_fields=["invoice"])
        old_qty = self.line.quantity
        payload = {
            "updates": [
                {"line_id": self.line.id, "quantity": 2, "price": 3.50},
            ]
        }
        response = self.client.post(
            self.url, data=json.dumps(payload), content_type="application/json"
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.line.refresh_from_db()
        self.assertEqual(self.line.quantity, old_qty)
