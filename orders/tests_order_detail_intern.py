"""Bestelpagina van een interne bestelling (VP-2c).

Een interne bestelling leest als bestelling voor het eigen verkooppunt: geen
klantgegevens, geen afhaalgegevens, geen betaalstap en geen geld. Regels bewerken
houdt de prijs op 0. Een klantbestelling blijft ongewijzigd.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from django.core import mail
from django.urls import reverse

from core.models import TenantStaff
from orders.models import Order, PickupLocation
from orders.services.status_track import build_status_track
from orders.tests_services_interne_bestelling import ZATERDAG, _InternBasis

# Zichtbare klant-, afhaal- en geldonderdelen; "Wacht op betaling" staat wel in de
# statuslog (de echte historie), dus die toetst de status-track apart.
GEEN_INTERN = (
    "Afhaaldatum",
    "Afhaallocatie",
    "Telefoon",
    "Bekijk klant",
    "order-detail-payment-card",
    "openSplitModal()",
    "Factuur aanmaken",
    "Automatisch herhalen",
)


class _DetailBasis(_InternBasis):
    def setUp(self) -> None:
        super().setUp()
        TenantStaff.objects.get_or_create(
            user=self.user, tenant=self.tenant, defaults={"role": TenantStaff.ROLE_OWNER}
        )
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER
        )
        self.client.force_login(self.user)
        self.order = self._maak(ZATERDAG, 5).order

    def _detail(self, order: Order | None = None):  # type: ignore[no-untyped-def]
        order = order or self.order
        return self.client.get(
            reverse("orders:detail", kwargs={"order_id": order.pk}),
        )


class DetailInternTests(_DetailBasis):
    def test_leest_als_interne_bestelling(self) -> None:
        response = self._detail()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Interne bestelling voor Markt Teststad")
        self.assertContains(response, "Gaat mee met de laadlijst voor Markt Teststad.")
        self.assertContains(response, "Bakdag wijzigen")
        self.assertContains(response, "Klaar voor vertrek")
        self.assertContains(response, "stuks · geen omzet")

    def test_geen_klant_afhaal_of_betaalteksten(self) -> None:
        response = self._detail()
        for tekst in GEEN_INTERN:
            with self.subTest(tekst=tekst):
                self.assertNotContains(response, tekst)

    def test_status_zonder_betaalstap(self) -> None:
        track = build_status_track(self.order, "/x/")
        self.assertEqual(
            [stap["value"] for stap in track], ["processing", "ready_pickup", "completed"]
        )
        self.assertEqual(track[1]["label"], "Klaar voor vertrek")

    def test_bestelpagina_van_andere_bakkerij_is_404(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(tenant=self.other_tenant)
        self.assertEqual(self._detail().status_code, 404)


class KlantbestellingOngewijzigdTests(_DetailBasis):
    def test_klantbestelling_houdt_afhaal_en_betaling(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(created_via="staff_backoffice")
        response = self._detail()
        self.assertContains(response, "Afhaaldatum")
        self.assertContains(response, "openSplitModal()")
        self.assertContains(response, "order-detail-payment-card")
        self.assertNotContains(response, "Interne bestelling voor")
        self.assertNotContains(response, "Klaar voor vertrek")


class BakdagWijzigenTests(_DetailBasis):
    def _post(self, **data: str):  # type: ignore[no-untyped-def]
        return self.client.post(
            reverse("orders:detail", kwargs={"order_id": self.order.pk}),
            data,
        )

    def test_dag_verzetten_zonder_mail(self) -> None:
        mail.outbox.clear()
        # De view toetst "niet in het verleden" tegen de echte datum: vaste dag ver vooruit.
        nieuwe = date(2030, 1, 9)
        self._post(pickup_date=nieuwe.isoformat(), notify_customer="true")
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, nieuwe)
        self.assertEqual(mail.outbox, [])

    def test_punt_blijft_vast(self) -> None:
        gewoon = PickupLocation.objects.create(tenant=self.tenant, name="Testwinkel")
        self._post(pickup_date=ZATERDAG.isoformat(), pickup_location=str(gewoon.pk))
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_location, self.punt)


class RegelsBlijvenNulTests(_DetailBasis):
    def _api(self, naam: str, body: dict) -> int:  # type: ignore[type-arg]
        response = self.client.post(
            reverse(f"orders:{naam}", kwargs={"order_id": self.order.pk}),
            json.dumps(body),
            content_type="application/json",
        )
        return response.status_code

    def _bedragen(self) -> set[Decimal]:
        self.order.refresh_from_db()
        regels = {regel.total_price for regel in self.order.lines.all()}
        return regels | {self.order.total}

    def test_product_toevoegen_blijft_nul(self) -> None:
        tweede = self._product("Testbrood twee")
        self.assertEqual(
            self._api("api_add_line", {"product_id": tweede.pk, "quantity": 2, "force": True}), 200
        )
        self.assertEqual(self.order.lines.count(), 2)
        self.assertEqual(self._bedragen(), {Decimal("0.00")})

    def test_prijs_van_de_pagina_telt_niet(self) -> None:
        regel = self.order.lines.get()
        status = self._api(
            "api_update_lines",
            {"updates": [{"line_id": regel.pk, "quantity": 6, "price": 3.5}], "force": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.order.lines.get().quantity, 6)
        self.assertEqual(self._bedragen(), {Decimal("0.00")})

    def test_klantbestelling_houdt_haar_prijs(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(created_via="staff_backoffice")
        regel = self.order.lines.get()
        self._api(
            "api_update_lines",
            {"updates": [{"line_id": regel.pk, "quantity": 2, "price": 3.5}], "force": True},
        )
        self.order.refresh_from_db()
        self.assertEqual(self.order.total, Decimal("7.00"))
