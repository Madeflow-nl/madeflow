"""Nieuwe bestelling met klanttype "intern": bestellen voor een eigen verkooppunt.

Het formulier kent de keuze ``customer_type=intern`` met een eigen verkooppunt;
de view geeft die door aan ``maak_interne_bestelling``. Prijs, betaalwijze en
factuurwens uit de POST tellen dan niet: de service zet alles op nul en cod.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core import mail
from django.urls import reverse

from core.models import Tenant
from orders.forms import OrderCreateForm
from orders.models import Order, OrderCreatedVia, PickupLocation
from orders.tests_order_create_view import OrderCreateViewTestBase

TOEKOMST = date(2030, 1, 9)


class _InternBasis(OrderCreateViewTestBase):
    def setUp(self) -> None:
        super().setUp()
        # Vaste dag ver vooruit: de view toetst 'niet in het verleden' op de echte datum.
        self.dag = TOEKOMST
        self.punt = PickupLocation.objects.create(
            tenant=self.tenant, name="Markt Teststad", type="market", is_eigen_verkooppunt=True
        )

    def _intern_data(self, **overrides: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "customer_type": "intern",
            "eigen_verkooppunt": str(self.punt.pk),
            "pickup_date": self.dag.isoformat(),
            "fulfilment_type": "pickup",
            "order_lines_json": json.dumps([{"product_id": self.product.pk, "quantity": 4}]),
        }
        data.update(overrides)
        return data


class InternFormTests(_InternBasis):
    def _form(self, **overrides: Any) -> OrderCreateForm:
        return OrderCreateForm(self._intern_data(**overrides), tenant=self.tenant)

    def test_geldig_zonder_betaalwijze(self) -> None:
        form = self._form()
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["eigen_verkooppunt"], self.punt)

    def test_zonder_punt_is_fout(self) -> None:
        form = self._form(eigen_verkooppunt="")
        self.assertFalse(form.is_valid())
        self.assertIn("eigen_verkooppunt", form.errors)

    def test_zonder_dag_is_fout(self) -> None:
        form = self._form(pickup_date="")
        self.assertFalse(form.is_valid())
        self.assertIn("pickup_date", form.errors)

    def test_gewone_locatie_is_geen_punt(self) -> None:
        form = self._form(eigen_verkooppunt=str(self.location.pk))
        self.assertFalse(form.is_valid())
        self.assertIn("eigen_verkooppunt", form.errors)

    def test_inactief_punt_is_fout(self) -> None:
        self.punt.is_active = False
        self.punt.save(update_fields=["is_active"])
        self.assertFalse(self._form().is_valid())

    def test_punt_van_andere_bakkerij_is_fout(self) -> None:
        ander = Tenant.objects.create(name="Andere Bakkerij", slug="andere-test")
        vreemd = PickupLocation.objects.create(
            tenant=ander, name="Markt Elders", is_eigen_verkooppunt=True
        )
        form = self._form(eigen_verkooppunt=str(vreemd.pk))
        self.assertFalse(form.is_valid())
        self.assertIn("eigen_verkooppunt", form.errors)

    def test_klantbestelling_zonder_betaalwijze_blijft_fout(self) -> None:
        form = OrderCreateForm(self._valid_post_data(payment_method=""), tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("payment_method", form.errors)

    def test_betaalverzoek_toets_slaat_intern_over(self) -> None:
        """Een meegestuurde mollie-keuze telt niet voor intern (geen Mollie-fout)."""
        form = self._form(payment_method="mollie")
        self.assertTrue(form.is_valid(), form.errors)


class InternViewTests(_InternBasis):
    def setUp(self) -> None:
        super().setUp()
        self._login()

    def _post(self, data: dict[str, Any]) -> Any:
        return self.client.post(reverse("orders:create"), data)

    def test_maakt_interne_bestelling(self) -> None:
        mail.outbox.clear()
        response = self._post(self._intern_data(payment_method="mollie", wants_invoice="on"))

        order = Order.objects.get()
        self.assertRedirects(
            response,
            reverse("orders:detail", kwargs={"order_id": order.pk}),
            fetch_redirect_response=False,
        )
        self.assertEqual(order.created_via, OrderCreatedVia.INTERN)
        self.assertEqual(order.pickup_location, self.punt)
        self.assertEqual(order.pickup_date, self.dag)
        self.assertEqual(order.payment_method, "cod")
        self.assertFalse(order.wants_invoice)
        self.assertEqual(order.total, Decimal("0.00"))
        self.assertEqual(order.lines.get().quantity, 4)
        self.assertEqual(order.customer.eigen_verkooppunt, self.punt)
        self.assertEqual(mail.outbox, [])
        meldingen = [str(m) for m in get_messages(response.wsgi_request)]
        self.assertTrue(
            any(m.startswith("Aangemaakt. Staat in de productie van") for m in meldingen),
            meldingen,
        )

    def test_klant_uit_post_telt_niet(self) -> None:
        self._post(self._intern_data(existing_customer=str(self.customer.pk)))
        self.assertNotEqual(Order.objects.get().customer, self.customer)

    def test_zonder_punt_geen_bestelling(self) -> None:
        response = self._post(self._intern_data(eigen_verkooppunt=""))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Order.objects.exists())
        meldingen = [str(m) for m in get_messages(response.wsgi_request)]
        self.assertIn("Kies een eigen verkooppunt.", meldingen)

    def test_zonder_dag_meldt_de_dag(self) -> None:
        response = self._post(self._intern_data(pickup_date=""))
        self.assertFalse(Order.objects.exists())
        meldingen = [str(m) for m in get_messages(response.wsgi_request)]
        self.assertIn("Kies de dag waarvoor je bakt.", meldingen)

    def test_punt_van_andere_bakkerij_geen_bestelling(self) -> None:
        ander = Tenant.objects.create(name="Andere Bakkerij", slug="andere-test")
        vreemd = PickupLocation.objects.create(
            tenant=ander, name="Markt Elders", is_eigen_verkooppunt=True
        )
        response = self._post(self._intern_data(eigen_verkooppunt=str(vreemd.pk)))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Order.objects.exists())

    def test_zonder_producten_geen_bestelling(self) -> None:
        response = self._post(self._intern_data(order_lines_json="[]"))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Order.objects.exists())

    def test_zonder_bestelrechten_geen_bestelling(self) -> None:
        User.objects.create_user(username="geenstaf", password="testpass123")
        self.client.logout()
        self.client.login(username="geenstaf", password="testpass123")
        response = self._post(self._intern_data())
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Order.objects.exists())

    def test_klantbestelling_ongewijzigd(self) -> None:
        response = self._post(self._valid_post_data())
        self.assertRedirects(response, reverse("orders:create"), fetch_redirect_response=False)
        order = Order.objects.get()
        self.assertEqual(order.created_via, OrderCreatedVia.STAFF_BACKOFFICE)
        self.assertEqual(order.customer, self.customer)

    def test_meldt_wat_buiten_deeg_en_boven_limiet_valt(self) -> None:
        from unittest import mock

        from orders.services import interne_bestelling as service

        echt = service.maak_interne_bestelling

        def met_overschot(*args: Any, **kwargs: Any) -> service.InterneBestelling:
            order = echt(*args, **kwargs).order
            return service.InterneBestelling(
                order=order, buiten_deeg={self.product.pk: 3}, boven_limiet={self.product.pk: 2}
            )

        with mock.patch(
            "orders.views.order_create.maak_interne_bestelling", side_effect=met_overschot
        ):
            response = self._post(self._intern_data())

        meldingen = [str(m) for m in get_messages(response.wsgi_request)]
        self.assertIn("3 meer dan er in het deeg past; bak die er zelf bij.", meldingen)
        self.assertIn("2 boven de limiet; mag wel, de webshop verkoopt dan niets meer.", meldingen)


class InternKnopTests(_InternBasis):
    def setUp(self) -> None:
        super().setUp()
        self._login()

    def test_knop_zichtbaar_met_punt(self) -> None:
        response = self.client.get(reverse("orders:create"))
        self.assertContains(response, "kiesIntern()")
        self.assertContains(response, f'<option value="{self.punt.pk}">Markt Teststad</option>')

    def test_knop_weg_zonder_actief_punt(self) -> None:
        self.punt.is_active = False
        self.punt.save(update_fields=["is_active"])
        response = self.client.get(reverse("orders:create"))
        self.assertNotContains(response, "kiesIntern()")
        self.assertNotContains(response, "Markt Teststad")

    def test_gewone_locatie_geeft_geen_knop(self) -> None:
        self.punt.is_eigen_verkooppunt = False
        self.punt.save(update_fields=["is_eigen_verkooppunt"])
        self.assertNotContains(self.client.get(reverse("orders:create")), "kiesIntern()")
