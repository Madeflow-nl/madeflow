"""De schrijfroute van de ovenwekker: wat wordt vastgelegd en wat wordt geweigerd (ADR-0017)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from django.core.cache import cache
from django.urls import resolve, reverse

from api.views.oven_screen_bake import OvenScreenBakeView
from core.test_base import FrozenTimeMixin, LokaleApparatenAanMixin, TwoTenantTestCase
from production.models import GemeldeBak
from production.services.oven_screen_device import (
    issue_oven_screen_credential,
    revoke_oven_screen_credential,
)
from products.models import Product

PATH = "/api/v1/oven-screen/bakes/"


class OvenScreenBakeRouteTests(LokaleApparatenAanMixin, FrozenTimeMixin, TwoTenantTestCase):
    FIXED_NOW = datetime(2026, 8, 26, 12, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.issued = issue_oven_screen_credential(
            tenant=self.tenant, label="Oven route", actor=self.user
        )
        self.host = f"backoffice.{self.TENANT_DOMAIN}"
        self.authorization = f"OvenScreen {self.issued.raw_secret}"
        self.brood = Product.objects.create(name="Proefbrood", tenant=self.tenant)
        self.vreemd = Product.objects.create(name="Vreemd", tenant=self.other_tenant)

    def _bak(self, **extra: Any) -> dict[str, Any]:
        return {
            "product_id": self.brood.pk,
            "quantity": 18,
            "completed_at": "2026-08-26T09:50:00Z",
            "bake_id": "bak-0001-abcdef",
            **extra,
        }

    def _post(self, data: Any = None, **kw: Any) -> Any:
        alle: dict[str, Any] = {"HTTP_HOST": self.host, "HTTP_AUTHORIZATION": self.authorization}
        alle.update(kw)
        headers: dict[str, Any] = {k: v for k, v in alle.items() if v is not None}
        return self.client.post(
            PATH, self._bak() if data is None else data, content_type="application/json", **headers
        )

    def test_route_wijst_naar_de_bakview(self) -> None:
        self.assertEqual(reverse("api:oven-screen-bakes"), PATH)
        self.assertIs(getattr(resolve(PATH).func, "cls", None), OvenScreenBakeView)

    def test_geldige_bak_wordt_vastgelegd(self) -> None:
        antwoord = self._post()
        self.assertEqual(antwoord.status_code, 201)
        self.assertEqual(antwoord.json(), {"code": "recorded"})
        self.assertEqual(antwoord["Cache-Control"], "private, no-store")
        bak = GemeldeBak.objects.get()
        self.assertEqual(
            (bak.tenant, bak.product, bak.aantal, bak.device_id),
            (self.tenant, self.brood, 18, self.issued.device.pk),
        )

    def test_herhaling_verandert_niets(self) -> None:
        self._post()
        antwoord = self._post(self._bak(quantity=99))
        self.assertEqual(antwoord.status_code, 200)
        self.assertEqual(antwoord.json(), {"code": "already_recorded"})
        self.assertEqual(GemeldeBak.objects.get().aantal, 18)

    def test_zonder_of_met_verkeerde_credential_dezelfde_401(self) -> None:
        for authorization in (None, "OvenScreen fout", "Bearer fout", "Basic fout", "Token fout"):
            with self.subTest(authorization=authorization):
                antwoord = self._post(HTTP_AUTHORIZATION=authorization)
                self.assertEqual(antwoord.status_code, 401)
                self.assertEqual(antwoord.json(), {"code": "authentication_failed"})
        self.assertFalse(GemeldeBak.objects.exists())

    def test_ingetrokken_credential_wordt_geweigerd(self) -> None:
        revoke_oven_screen_credential(
            tenant=self.tenant, device_id=self.issued.device.pk, actor=self.user
        )
        self.assertEqual(self._post().status_code, 401)

    def test_medewerkersessie_is_geen_ovencredential(self) -> None:
        antwoord = self._post(HTTP_AUTHORIZATION=None)  # self.client is ingelogd als medewerker
        self.assertEqual(antwoord.status_code, 401)

    def test_credential_werkt_niet_op_de_host_van_een_andere_bakkerij(self) -> None:
        antwoord = self._post(HTTP_HOST=f"backoffice.{self.OTHER_DOMAIN}")
        self.assertEqual(antwoord.status_code, 401)
        self.assertFalse(GemeldeBak.objects.exists())

    def test_product_van_andere_bakkerij_wordt_geweigerd(self) -> None:
        antwoord = self._post(self._bak(product_id=self.vreemd.pk))
        self.assertEqual(antwoord.status_code, 400)
        self.assertEqual(antwoord.json(), {"code": "invalid_request"})
        self.assertFalse(GemeldeBak.objects.exists())

    def test_ongeldige_invoer_geeft_een_kale_400(self) -> None:
        for data in (
            self._bak(naam="extra veld"),
            {k: v for k, v in self._bak().items() if k != "bake_id"},
            self._bak(quantity=0),
            self._bak(completed_at="2026-08-20T09:50:00Z"),  # ouder dan twee dagen
            self._bak(completed_at="2026-08-26T10:30:00Z"),  # in de toekomst
            ["geen", "object"],
        ):
            with self.subTest(data=data):
                antwoord = self._post(data)
                self.assertEqual(antwoord.status_code, 400)
                self.assertEqual(antwoord.json(), {"code": "invalid_request"})
        kapot = self.client.post(
            PATH,
            "{geen json",
            content_type="application/json",
            HTTP_HOST=self.host,
            HTTP_AUTHORIZATION=self.authorization,
        )
        self.assertEqual(kapot.status_code, 400)
        formulier = self.client.post(
            PATH, self._bak(), HTTP_HOST=self.host, HTTP_AUTHORIZATION=self.authorization
        )
        self.assertEqual(formulier.status_code, 400)
        self.assertFalse(GemeldeBak.objects.exists())

    def test_andere_methodes_geven_405(self) -> None:
        for method in ("get", "put", "patch", "delete"):
            with self.subTest(method=method):
                antwoord = getattr(self.client, method)(
                    PATH, HTTP_HOST=self.host, HTTP_AUTHORIZATION=self.authorization
                )
                self.assertEqual(antwoord.status_code, 405)
                self.assertEqual(antwoord.json(), {"code": "method_not_allowed"})

    def test_rem_telt_ook_pogingen_met_een_foute_credential(self) -> None:
        for _ in range(60):
            self.assertEqual(self._post(HTTP_AUTHORIZATION="OvenScreen fout").status_code, 401)
        geblokkeerd = self._post()
        self.assertEqual(geblokkeerd.status_code, 403)
        self.assertEqual(geblokkeerd.json(), {"code": "forbidden"})
        self.assertFalse(GemeldeBak.objects.exists())
