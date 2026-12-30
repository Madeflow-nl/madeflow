"""POST /api/herroepen/opzoeken/ en /bevestigen/ (herroepingsknop COMMIT_04)."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest import mock

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Herroeping, Order, OrderLine
from orders.services.herroeping import NIET_GEVONDEN, SLEUTEL_VERLOPEN
from products.models import Product

OPZOEKEN = "/api/herroepen/opzoeken/"
BEVESTIGEN = "/api/herroepen/bevestigen/"


@override_settings(RATELIMIT_ENABLE=False)
class HerroepenApiBasis(FrozenTimeMixin, TwoTenantTestCase):
    FIXED_NOW = datetime(2026, 10, 8, 14, 32, 0)

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        product = Product.objects.create(
            tenant=self.tenant, name="Koffie", vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("16"),
            fulfilment_type="delivery",
            shipping_method="pakket",
            status="processing",
        )
        self.regel = OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=2,
            unit_price=Decimal("8"),
            total_price=Decimal("16"),
        )
        self.api = APIClient()

    def _post(self, url: str, data: dict[str, Any], host: str | None = None) -> Any:
        return self.api.post(url, data, format="json", HTTP_HOST=host or self.TENANT_DOMAIN)

    def _opzoeken(self, **extra: Any) -> Any:
        data = {
            "naam": "Test Klant",
            "email": "test@example.com",
            "bestelnummer": self.order.order_number,
        }
        data.update(extra)
        return self._post(OPZOEKEN, data)


class OpzoekenTests(HerroepenApiBasis):
    def test_gevonden_zonder_adres_of_bedragen(self) -> None:
        resp = self._opzoeken()
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        self.assertEqual(set(body), {"bestelnummer", "besteldatum", "regels", "sleutel"})
        self.assertEqual(body["besteldatum"], "2026-10-08")
        self.assertEqual(body["regels"][0]["orderregel_id"], self.regel.pk)
        self.assertEqual(body["regels"][0]["max"], 2)
        for verboden in ("total", "prijs", "price", "adres", "address", "phone", "telefoon"):
            self.assertNotIn(verboden, resp.content.decode().lower())

    def test_niet_gevonden_is_neutraal(self) -> None:
        for extra in ({"email": "ander@example.com"}, {"bestelnummer": "XXX-2026-0001"}):
            resp = self._opzoeken(**extra)
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.json()["error"], NIET_GEVONDEN)

    def test_andere_bakker_op_eigen_host(self) -> None:
        resp = self._post(
            OPZOEKEN,
            {
                "naam": "X",
                "email": "test@example.com",
                "bestelnummer": self.order.order_number,
            },
            host=self.OTHER_DOMAIN,
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"], NIET_GEVONDEN)

    def test_turnstile_fout(self) -> None:
        with mock.patch("api.views.webshop_herroeping.verify_turnstile", return_value=False):
            resp = self._opzoeken(turnstile_token="fout")
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()["code"], "turnstile_failed")

    def test_rem_per_emailadres(self) -> None:
        for _ in range(5):
            self.assertEqual(self._opzoeken(bestelnummer="RADEN-1").status_code, 400)
        self.assertEqual(self._opzoeken(bestelnummer="RADEN-2").status_code, 429)

    def test_rem_per_bestelnummer(self) -> None:
        for i in range(5):
            self.assertEqual(self._opzoeken(email=f"raad{i}@example.com").status_code, 400)
        self.assertEqual(self._opzoeken(email="raad9@example.com").status_code, 429)


@override_settings(RATELIMIT_ENABLE=True)
class OpzoekenIpRemTests(HerroepenApiBasis):
    def test_elfde_poging_per_uur_per_ip(self) -> None:
        for i in range(10):
            self.assertEqual(
                self._opzoeken(email=f"a{i}@example.com", bestelnummer=f"N-{i}").status_code, 400
            )
        # django-ratelimit block=True geeft projectbreed 403 (zie test_webshop_retour).
        self.assertEqual(self._opzoeken(email="z@example.com", bestelnummer="N-9").status_code, 403)


class BevestigenTests(HerroepenApiBasis):
    def _sleutel(self) -> str:
        return str(self._opzoeken().json()["sleutel"])

    def test_bevestigen_geeft_tijdstip(self) -> None:
        resp = self._post(
            BEVESTIGEN,
            {
                "sleutel": self._sleutel(),
                "regels": [{"orderregel_id": self.regel.pk, "aantal": 1, "prijs": "0.01"}],
                "naam": "Iemand anders",
            },
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.json()["ontvangen_op"], "donderdag 8 oktober 2026 om 14:32")
        h = Herroeping.objects.for_tenant(self.tenant).get()
        self.assertEqual((h.naam, h.email), ("Test Klant", "test@example.com"))
        self.assertTrue(h.voor_verzending)

    def test_hele_bestelling(self) -> None:
        resp = self._post(BEVESTIGEN, {"sleutel": self._sleutel(), "hele_bestelling": True})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Herroeping.objects.for_tenant(self.tenant).get().regels.get().aantal, 2)

    def test_verlopen_sleutel(self) -> None:
        # Vaste klok voor ondertekenen én lezen: niet afhankelijk van de echte tijd.
        begin = timezone.now().timestamp()
        with mock.patch("django.core.signing.time.time", return_value=begin):
            sleutel = self._sleutel()
        later = begin + timedelta(minutes=31).total_seconds()
        with mock.patch("django.core.signing.time.time", return_value=later):
            resp = self._post(BEVESTIGEN, {"sleutel": sleutel, "hele_bestelling": True})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"], SLEUTEL_VERLOPEN)

    def test_sleutel_op_andere_bakker(self) -> None:
        resp = self._post(
            BEVESTIGEN,
            {"sleutel": self._sleutel(), "hele_bestelling": True},
            host=self.OTHER_DOMAIN,
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"], SLEUTEL_VERLOPEN)
        self.assertFalse(Herroeping.objects.for_tenant(self.tenant).exists())

    def test_vervalste_sleutel(self) -> None:
        resp = self._post(BEVESTIGEN, {"sleutel": "nep:sleutel", "hele_bestelling": True})
        self.assertEqual(resp.status_code, 400)
