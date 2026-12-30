"""Contracttests voor de ingang van de printbrug (PLAN_BONPRINTERS C5b, ADR-0024)."""

from __future__ import annotations

import base64
from typing import Any, cast

from django.core.cache import cache
from django.core.handlers.wsgi import WSGIRequest
from django.urls import resolve
from rest_framework.test import APIRequestFactory

from api.views.printbrug import PrintOpdrachtenView, PrintResultaatView
from core.middleware import TenantRoutingMiddleware
from core.test_base import TwoTenantTestCase
from kassa.models_bonprinter import BonPrinter, PrintJob
from kassa.services.printbrug import maak_printbrug, trek_printbrug_in

OPDRACHTEN = "/api/v1/printbrug/opdrachten/"


class PrintbrugViewTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.uit = maak_printbrug(tenant=self.tenant, naam="Balie 1", actor=self.user)
        self.printer = BonPrinter.objects.create(
            tenant=self.tenant, naam="Balie", adres="192.168.2.222"
        )
        self.job = PrintJob.objects.create(
            tenant=self.tenant, printer=self.printer, soort="Bar", inhoud=b"\x1b@bon", sleutel="k"
        )

    def _request(
        self,
        method: str,
        path: str,
        sleutel: str | None = None,
        data: Any = None,
        tenant: object = None,
        ip: str = "192.0.2.10",
    ) -> WSGIRequest:
        extra = {"REMOTE_ADDR": ip}
        if sleutel is not None:
            extra["HTTP_AUTHORIZATION"] = f"PrintBrug {sleutel}"
        maker = getattr(APIRequestFactory(), method)
        request = cast(WSGIRequest, maker(path, data=data, format="json", **extra))
        request.tenant = tenant or self.tenant  # type: ignore[attr-defined]
        return request

    def _opdrachten(self, **kw: Any) -> Any:
        return PrintOpdrachtenView.as_view()(self._request("get", OPDRACHTEN, **kw))

    def _resultaat(self, job_id: int, data: Any, **kw: Any) -> Any:
        path = f"{OPDRACHTEN}{job_id}/resultaat/"
        return PrintResultaatView.as_view()(
            self._request("post", path, data=data, **kw), job_id=job_id
        )

    def test_routes_bestaan(self) -> None:
        self.assertEqual(getattr(resolve(OPDRACHTEN).func, "view_class", None), PrintOpdrachtenView)
        resultaat = resolve(f"{OPDRACHTEN}5/resultaat/").func
        self.assertEqual(getattr(resultaat, "view_class", None), PrintResultaatView)

    def test_ingang_staat_ook_op_de_kassa_host(self) -> None:
        # De app leidt de server af van het kassa-adres (C9: 404 op de kassa-host).
        for urlconf in ("kassa.urls", "shop.urls"):
            ophalen = resolve(OPDRACHTEN, urlconf=urlconf).func
            self.assertEqual(getattr(ophalen, "view_class", None), PrintOpdrachtenView)
            resultaat = resolve(f"{OPDRACHTEN}5/resultaat/", urlconf=urlconf).func
            self.assertEqual(getattr(resultaat, "view_class", None), PrintResultaatView)

    def test_hele_keten_via_de_kassa_host(self) -> None:
        # Door alle middleware heen: ophalen en terugmelden op kassa.<domein>, zonder sessie.
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        TenantRoutingMiddleware.invalidate_cache()
        kop = {"HTTP_HOST": "kassa.testbakkerij.nl"}
        kop["HTTP_AUTHORIZATION"] = f"PrintBrug {self.uit.raw_secret}"
        antwoord = self.client.get(OPDRACHTEN, **kop)  # type: ignore[arg-type]
        self.assertEqual(antwoord.status_code, 200)
        self.assertEqual([o["id"] for o in antwoord.json()["opdrachten"]], [self.job.pk])
        terug = self.client.post(
            f"{OPDRACHTEN}{self.job.pk}/resultaat/",
            data={"geprint": True},
            content_type="application/json",
            **kop,  # type: ignore[arg-type]
        )
        self.assertEqual(terug.status_code, 200)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, "geprint")

    def test_ophalen_en_geprint_melden(self) -> None:
        antwoord = self._opdrachten(sleutel=self.uit.raw_secret)
        self.assertEqual(antwoord.status_code, 200)
        [opdracht] = antwoord.data["opdrachten"]
        self.assertEqual(base64.b64decode(opdracht["inhoud"]), b"\x1b@bon")
        self.assertEqual(opdracht["printer"]["adres"], "192.168.2.222")
        self.assertEqual(opdracht["printer"]["poort"], 9100)
        klaar = self._resultaat(self.job.pk, {"geprint": True}, sleutel=self.uit.raw_secret)
        self.assertEqual(klaar.data, {"id": self.job.pk, "status": "geprint"})

    def test_zonder_of_met_foute_sleutel_401(self) -> None:
        self.assertEqual(self._opdrachten().status_code, 401)
        self.assertEqual(self._opdrachten(sleutel="pbr_" + "Z" * 43).status_code, 401)
        self.assertEqual(
            self._opdrachten(sleutel=self.uit.raw_secret, tenant=self.other_tenant).status_code, 401
        )
        trek_printbrug_in(tenant=self.tenant, brug_id=self.uit.brug.pk, actor=self.user)
        self.assertEqual(self._opdrachten(sleutel=self.uit.raw_secret).status_code, 401)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, "wacht")

    def test_resultaat_van_opdracht_die_niet_van_deze_brug_is_409(self) -> None:
        antwoord = self._resultaat(self.job.pk, {"geprint": True}, sleutel=self.uit.raw_secret)
        self.assertEqual(antwoord.status_code, 409)

    def test_ongeldig_resultaat_400(self) -> None:
        self._opdrachten(sleutel=self.uit.raw_secret)
        antwoord = self._resultaat(
            self.job.pk, {"geprint": False, "printerstatus": "brand"}, sleutel=self.uit.raw_secret
        )
        self.assertEqual(antwoord.status_code, 400)

    def test_rem_per_ip_ook_voor_foute_sleutels(self) -> None:
        for _ in range(120):
            self._opdrachten(sleutel="pbr_" + "Z" * 43, ip="192.0.2.99")
        self.assertEqual(
            self._opdrachten(sleutel=self.uit.raw_secret, ip="192.0.2.99").status_code, 429
        )
        self.assertEqual(
            self._opdrachten(sleutel=self.uit.raw_secret, ip="192.0.2.11").status_code, 200
        )
