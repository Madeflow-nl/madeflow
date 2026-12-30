"""De cap-weigering ("Bestelling niet mogelijk: ...") in vier talen (BO04T134).

``str(exc)`` blijft de Nederlandse bron voor logs en vergelijkingen; alleen het scherm
krijgt de vertaalde zin (webshop-API en backoffice-API).
"""

from __future__ import annotations

import datetime
import json
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone, translation

from api.tests._base import OrderCreateEndpointTestBase
from core.test_base import FrozenTimeMixin
from orders.models import OrderLine
from orders.services.capacity_error import (
    CapacityError,
    CapacityProblem,
    bakker_tekst,
    klant_tekst,
)
from orders.tests_language_hulp import BestellingTaalTestCase
from products.models import Product, ProductPrice

DAG = datetime.date(2026, 5, 13)


def _probleem(**extra: object) -> CapacityProblem:
    velden: dict[str, object] = {
        "product_id": 1,
        "product_name": "Desembrood",
        "requested": 6,
        "available": 4,
        "fulfilment_date": DAG,
    }
    velden.update(extra)
    return CapacityProblem(**velden)  # type: ignore[arg-type]


class CapaciteitZinnenTests(SimpleTestCase):
    def test_bron_blijft_nederlands_en_het_scherm_volgt_de_taal(self) -> None:
        fout = CapacityError([_probleem()])
        verwacht = {
            "nl": "Bestelling niet mogelijk: Desembrood - nog 4 beschikbaar (gevraagd: 6).",
            "en": "Order not possible: Desembrood - 4 still available (requested: 6).",
            "de": "Bestellung nicht möglich: Desembrood - noch 4 verfügbar (angefragt: 6).",
            "fr": "Commande impossible : Desembrood - disponibilité restante : 4 (demandé : 6).",
        }
        for taal, zin in verwacht.items():
            with translation.override(taal):
                self.assertEqual(klant_tekst(fout), zin)
                self.assertEqual(str(fout), verwacht["nl"])

    def test_pot_opsomming_en_wijzigzin(self) -> None:
        pot = _probleem(
            pool_name="Wit basisdeeg",
            pool_available_kilos=Decimal("2.5"),
            pool_requested_kilos=Decimal("4"),
            pool_product_names=("Desem", "Pistolet", "Waldkorn"),
        )
        with translation.override("en"):
            self.assertEqual(
                klant_tekst(CapacityError([pot])),
                "Order not possible: Desem, Pistolet and Waldkorn - sold out at these quantities, "
                "fewer is possible.",
            )
            self.assertEqual(
                bakker_tekst(CapacityError([pot])),
                "Order not possible: Wit basisdeeg - not enough dough for this combination "
                "(2.5 kg left, requested: 4 kg).",
            )
            self.assertEqual(
                bakker_tekst(CapacityError([_probleem(available=0)], wijziging=True)),
                "Change not possible: Desembrood - 0 still available (requested: 6).",
            )
        with translation.override("nl"):
            self.assertEqual(
                bakker_tekst(CapacityError([_probleem(available=0)], wijziging=True)),
                "Wijziging niet mogelijk: Desembrood - nog 0 beschikbaar (gevraagd: 6).",
            )

    def test_eigen_tekst_blijft_zoals_de_caller_hem_gaf(self) -> None:
        fout = CapacityError([_probleem()], message="Zelf gekozen zin.")
        with translation.override("en"):
            self.assertEqual(klant_tekst(fout), "Zelf gekozen zin.")


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class CapaciteitWebshopTests(FrozenTimeMixin, OrderCreateEndpointTestBase):
    def test_de_webshop_toont_de_zin_in_de_taal_van_de_bezoeker(self, _t: MagicMock) -> None:
        cache.clear()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.product.daily_capacity = 3
        self.product.save(update_fields=["daily_capacity"])
        data = self._pickup_order_data()
        data["pickup_date"] = DAG.isoformat()
        data["lines"] = [{"product_id": self.product.pk, "quantity": 5}]
        verwacht = {
            "nl": "Bestelling niet mogelijk: Brood - nog 3 beschikbaar (gevraagd: 5).",
            "en": "Order not possible: Brood - 3 still available (requested: 5).",
        }
        for taal, zin in verwacht.items():
            self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
            response = self.client.post("/api/orders/", data, format="json")
            self.assertEqual(response.status_code, 400, response.content)
            self.assertEqual(response.json()["error"], zin, taal)


@override_settings(ALLOWED_HOSTS=["*"])
class CapaciteitBackofficeTests(BestellingTaalTestCase):
    def test_de_backoffice_toont_de_wijzigzin_in_de_taal_van_de_medewerker(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR002",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=5,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("3.50")
        )
        order = self.maak_bestelling(pickup_date=timezone.localdate() + datetime.timedelta(days=1))
        regel = OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=Decimal("3.50"),
            total_price=Decimal("3.50"),
            total_tax=Decimal("0.29"),
            tax_rate=Decimal("0.0900"),
        )
        body = json.dumps({"updates": [{"line_id": regel.id, "quantity": 9, "price": 3.50}]})
        verwacht = {
            "nl": "Wijziging niet mogelijk: Brood - nog 5 beschikbaar (gevraagd: 9).",
            "de": "Änderung nicht möglich: Brood - noch 5 verfügbar (angefragt: 9).",
        }
        for taal, zin in verwacht.items():
            response = self.client_voor(taal).post(
                reverse("orders:api_update_lines", args=[order.id]),
                data=body,
                content_type="application/json",
            )
            self.assertEqual(response.status_code, 400, response.content)
            self.assertEqual(response.json()["error"], zin, taal)
            self.assertEqual(len(response.json()["capacity_problems"]), 1)

    def test_regel_toevoegen_levert_ook_capacity_problems_voor_de_pagina(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR003",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=2,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("3.50")
        )
        order = self.maak_bestelling(pickup_date=timezone.localdate() + datetime.timedelta(days=1))
        response = self.client_voor("en").post(
            reverse("orders:api_add_line", args=[order.id]),
            data=json.dumps({"product_id": product.id, "quantity": 9}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("2 still available", response.json()["error"])
        self.assertEqual(response.json()["capacity_problems"][0]["available"], 2)
