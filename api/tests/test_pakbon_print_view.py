"""Contracttests voor het dag-endpoint van de pakbon-print-agent."""

from __future__ import annotations

import logging
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from typing import Any, cast
from unittest.mock import patch

import pypdf
from django.core.cache import cache
from django.core.handlers.wsgi import WSGIRequest
from django.urls import resolve, reverse
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from api.authentication.pakbon_print_agent import PakbonPrintAgentPrincipal
from api.views.pakbon_print import PakbonPrintDagView
from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, LokaleApparatenAanMixin, TwoTenantTestCase
from orders.models import Order, OrderLine, PakbonPrintRun, PickupLocation
from orders.services.pakbon_print_agent import (
    issue_pakbon_print_credential,
    revoke_pakbon_print_credential,
)
from products.models import Product

PATH = "/api/v1/pakbon-print/dag/"


class PakbonPrintDagViewBase(LokaleApparatenAanMixin, FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.vandaag = timezone.localdate()
        self.factory = APIRequestFactory()
        self.view = PakbonPrintDagView.as_view()
        self.issued = issue_pakbon_print_credential(
            tenant=self.tenant, label="printer-bakkerij", actor=self.user
        )
        self.authorization = f"PakbonPrintAgent {self.issued.raw_secret}"
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.product = Product.objects.create(
            name="Brood", tenant=self.tenant, vat_category=self.vat_laag
        )

    def _order(self, **overrides: Any) -> Order:
        velden: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "order_date": timezone.now(),
            "fulfilment_type": "pickup",
            "pickup_date": self.vandaag,
            "pickup_location": self.location,
            "total": Decimal("5.00"),
        }
        velden.update(overrides)
        order = Order.objects.create(**velden)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
        )
        return order

    def _request(
        self,
        method: str = "get",
        *,
        authorization: str | None = None,
        other_tenant: bool = False,
        query: str = "",
        remote_addr: str = "192.0.2.10",
        cf_ip: str | None = None,
    ) -> WSGIRequest:
        headers: dict[str, str] = {"REMOTE_ADDR": remote_addr}
        if cf_ip is not None:
            headers["HTTP_CF_CONNECTING_IP"] = cf_ip
        if authorization is not None:
            headers["HTTP_AUTHORIZATION"] = authorization
        request = cast(WSGIRequest, getattr(self.factory, method)(PATH + query, **headers))
        request.tenant = (  # type: ignore[attr-defined]
            self.other_tenant if other_tenant else self.tenant
        )
        return request

    def _valid_request(self, method: str = "get", **kwargs: Any) -> WSGIRequest:
        return self._request(method, authorization=self.authorization, **kwargs)

    def _runs(self) -> list[PakbonPrintRun]:
        return list(PakbonPrintRun.objects.for_tenant(self.tenant))


class PakbonPrintDagViewTests(PakbonPrintDagViewBase):
    def test_happy_path_levert_pdf_met_aantal_en_registreert_een_run(self) -> None:
        self._order()
        self._order()
        self._order(status="cancelled")

        response = self.view(self._valid_request())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))
        self.assertEqual(response["X-Pakbon-Aantal"], "2")
        self.assertEqual(
            response["Content-Disposition"],
            f'attachment; filename="pakbonnen-{self.vandaag.isoformat()}.pdf"',
        )
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(len(pypdf.PdfReader(BytesIO(response.content)).pages), 2)

        runs = self._runs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].aantal_pakbonnen, 2)
        self.assertEqual(runs[0].datum, self.vandaag)
        self.assertEqual(runs[0].agent_id, self.issued.agent.pk)
        entry = ActivityLog.objects.for_tenant(self.tenant).get(action="pakbon_print_opgehaald")
        self.assertIsNone(entry.actor)
        self.assertEqual(entry.changes, {"datum": self.vandaag.isoformat(), "aantal": 2})

    def test_lege_dag_geeft_204_zonder_body_en_een_run_met_nul(self) -> None:
        response = self.view(self._valid_request())
        response.render()

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        runs = self._runs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].aantal_pakbonnen, 0)

    def test_zonder_verkeerde_ingetrokken_en_cross_tenant_auth_401_zonder_run(self) -> None:
        self._order()
        gevallen = [
            self._request(),
            self._request(authorization="PakbonPrintAgent pba_" + "Z" * 43),
            self._request(authorization="Bearer fout"),
            self._valid_request(other_tenant=True),
        ]
        for request in gevallen:
            response = self.view(request)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.data, {"code": "authentication_failed"})
            self.assertEqual(response["WWW-Authenticate"], "PakbonPrintAgent")

        self.assertTrue(
            revoke_pakbon_print_credential(tenant=self.tenant, agent_id=self.issued.agent.pk)
        )
        response = self.view(self._valid_request())
        self.assertEqual(response.status_code, 401)
        self.assertEqual(PakbonPrintRun.objects.count(), 0)  # tenant-unscoped

    def test_medewerkersessie_en_principal_van_andere_tenant_zijn_forbidden(self) -> None:
        for user in (
            self.user,
            PakbonPrintAgentPrincipal(agent_id=999, tenant_id=self.other_tenant.pk),
        ):
            request = self._request()
            force_authenticate(request, user=user)
            response = self.view(request)
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.data, {"code": "forbidden"})
        self.assertEqual(self._runs(), [])

    def test_datum_binnen_venster_werkt_en_buiten_venster_of_onleesbaar_geeft_400(self) -> None:
        gisteren = self.vandaag - timedelta(days=1)
        self._order(pickup_date=gisteren)

        response = self.view(self._valid_request(query=f"?datum={gisteren.isoformat()}"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-Pakbon-Aantal"], "1")
        self.assertEqual(self._runs()[0].datum, gisteren)

        over_acht_dagen = self.vandaag + timedelta(days=8)
        for query in (
            f"?datum={over_acht_dagen.isoformat()}",
            "?datum=2030-01-01",
            "?datum=morgen",
        ):
            with self.subTest(query=query):
                response = self.view(self._valid_request(query=query))
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.data["code"], "invalid_datum")
        self.assertEqual(len(self._runs()), 1)

    def test_niet_get_methodes_geven_405(self) -> None:
        for method in ("post", "put", "patch", "delete"):
            with self.subTest(method=method):
                response = self.view(self._valid_request(method))
                self.assertEqual(response.status_code, 405)
                self.assertEqual(response.data, {"code": "method_not_allowed"})

    def test_elfde_get_binnen_een_minuut_geeft_429(self) -> None:
        responses = [self.view(self._valid_request()) for _ in range(11)]

        self.assertEqual(responses[0].status_code, 204)
        self.assertEqual(responses[9].status_code, 204)
        self.assertEqual(responses[10].status_code, 429)
        self.assertEqual(responses[10].data, {"code": "throttled"})
        self.assertEqual(len(self._runs()), 10)

    def test_throttle_telt_ook_foute_tokens_mee(self) -> None:
        fout = "PakbonPrintAgent pba_" + "Z" * 43
        responses = [self.view(self._request(authorization=fout)) for _ in range(11)]

        self.assertEqual([r.status_code for r in responses[:10]], [401] * 10)
        self.assertEqual(responses[10].status_code, 429)
        self.assertEqual(responses[10].data, {"code": "throttled"})
        # Een ander IP staat los van deze teller.
        response = self.view(self._valid_request(remote_addr="192.0.2.99"))
        self.assertEqual(response.status_code, 204)

    def test_throttle_telt_ook_niet_get_met_fout_token(self) -> None:
        fout = "PakbonPrintAgent pba_" + "Z" * 43
        responses = [self.view(self._request("post", authorization=fout)) for _ in range(11)]

        self.assertEqual([r.status_code for r in responses[:10]], [401] * 10)
        self.assertEqual(responses[10].status_code, 429)

    def test_throttle_telt_per_cf_connecting_ip_achter_de_proxy(self) -> None:
        # Achter Cloudflare/Caddy is REMOTE_ADDR voor iedereen het Caddy-IP; de
        # teller loopt op CF-Connecting-IP, dus een aanvaller sluit de agent niet uit.
        fout = "PakbonPrintAgent pba_" + "Z" * 43
        for _ in range(10):
            self.view(
                self._request(authorization=fout, remote_addr="172.18.0.2", cf_ip="203.0.113.5")
            )
        geblokkeerd = self.view(
            self._request(authorization=fout, remote_addr="172.18.0.2", cf_ip="203.0.113.5")
        )
        self.assertEqual(geblokkeerd.status_code, 429)

        agent = self.view(self._valid_request(remote_addr="172.18.0.2", cf_ip="198.51.100.7"))
        self.assertEqual(agent.status_code, 204)
        # X-Forwarded-For telt niet: dezelfde CF-IP met een andere XFF blijft geblokkeerd.
        request = self._request(authorization=fout, remote_addr="172.18.0.2", cf_ip="203.0.113.5")
        request.META["HTTP_X_FORWARDED_FOR"] = "192.0.2.200"
        self.assertEqual(self.view(request).status_code, 429)

    def test_papierformaat_van_de_tenant_bepaalt_de_paginamaat(self) -> None:
        self._order()

        with patch("api.views.pakbon_print.get_packbon_paper_size", return_value="A4"):
            response = self.view(self._valid_request())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-Packbon-Paper"], "A4")
        pagina = pypdf.PdfReader(BytesIO(response.content)).pages[0]
        self.assertAlmostEqual(float(pagina.mediabox.width), 595.28, delta=1)

    def test_renderfout_geeft_503_zonder_run_en_zonder_klantdata_in_de_log(self) -> None:
        self._order()

        with (
            patch(
                "api.views.pakbon_print.generate_batch_packing_slip_pdf",
                side_effect=RuntimeError("klant geheim"),
            ),
            patch.object(logging.Logger, "_log") as log_call,
        ):
            response = self.view(self._valid_request())

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data, {"code": "pakbonnen_unavailable"})
        self.assertEqual(self._runs(), [])
        self.assertNotIn("klant geheim", repr(log_call.call_args_list))


class PakbonPrintDagRouteTests(PakbonPrintDagViewBase):
    def setUp(self) -> None:
        super().setUp()
        self.host = f"backoffice.{self.TENANT_DOMAIN}"

    def test_reverse_en_resolve_wijzen_naar_de_v1_route(self) -> None:
        self.assertEqual(reverse("api:pakbon-print-dag"), PATH)
        match = resolve(PATH)
        self.assertIs(getattr(match.func, "cls", None), PakbonPrintDagView)

    def test_get_werkt_via_tenanthost_en_route(self) -> None:
        self._order()

        response = self.client.get(PATH, HTTP_HOST=self.host, HTTP_AUTHORIZATION=self.authorization)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-Pakbon-Aantal"], "1")
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_zonder_auth_via_route_401_en_onbekende_host_404(self) -> None:
        response = self.client.get(PATH, HTTP_HOST=self.host)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"code": "authentication_failed"})

        response = self.client.get(
            PATH, HTTP_HOST="onbekend.example", HTTP_AUTHORIZATION=self.authorization
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self._runs(), [])
