"""Directe tests voor de dunne, nog niet geregistreerde oven-screen GET-view."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, cast
from unittest.mock import patch

from django.core.cache import cache
from django.core.handlers.wsgi import WSGIRequest
from django.test import override_settings
from django.urls import Resolver404, resolve, reverse
from rest_framework.test import APIRequestFactory, force_authenticate

from api.authentication.oven_screen import OvenScreenPrincipal
from api.views.oven_screen import OvenScreenWeekView
from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, LokaleApparatenAanMixin, TwoTenantTestCase
from orders.models import PickupLocation
from production.services.oven_screen_device import issue_oven_screen_credential


class OvenScreenWeekViewTests(LokaleApparatenAanMixin, FrozenTimeMixin, TwoTenantTestCase):
    FIXED_NOW = datetime(2026, 8, 26, 12, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.factory = APIRequestFactory()
        self.view = OvenScreenWeekView.as_view()
        self.issued = issue_oven_screen_credential(
            tenant=self.tenant,
            label="Oven links",
            actor=self.user,
        )
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            open_days=[4, 5, 6, 7],
            is_active=True,
        )

    def _request(
        self,
        method: str = "get",
        *,
        authorization: str | None = None,
        other_tenant: bool = False,
        remote_addr: str = "192.0.2.10",
    ) -> WSGIRequest:
        headers: dict[str, str] = {"REMOTE_ADDR": remote_addr}
        if authorization is not None:
            headers["HTTP_AUTHORIZATION"] = authorization
        factory_method = getattr(self.factory, method)
        request = cast(WSGIRequest, factory_method("/api/v1/oven-screen/week/", **headers))
        request.tenant = (  # type: ignore[attr-defined]
            self.other_tenant if other_tenant else self.tenant
        )
        return request

    def _valid_request(self, method: str = "get", **kwargs: Any) -> WSGIRequest:
        return self._request(
            method,
            authorization=f"OvenScreen {self.issued.raw_secret}",
            **kwargs,
        )

    def test_get_levert_strikt_manifest_met_acht_queries_en_geen_write(self) -> None:
        activity_count = ActivityLog.objects.for_tenant(self.tenant).count()

        with self.assertNumQueries(8):
            response = self.view(self._valid_request())
        response.render()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["days"]), 4)
        self.assertEqual(response["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertLessEqual(len(response.content), 131_072)
        self.assertEqual(ActivityLog.objects.for_tenant(self.tenant).count(), activity_count)

    def test_ontbrekende_en_verkeerde_auth_geven_dezelfde_minimale_401(self) -> None:
        responses = (
            self.view(self._request()),
            self.view(self._request(authorization="Bearer fout")),
            self.view(self._valid_request(other_tenant=True)),
        )
        for response in responses:
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.data, {"code": "authentication_failed"})
            self.assertEqual(response["WWW-Authenticate"], "OvenScreen")
            self.assertEqual(response["Cache-Control"], "private, no-store")

    def test_medewerkersessie_is_geen_ovenprincipal(self) -> None:
        request = self._request()
        force_authenticate(request, user=self.user)

        response = self.view(request)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data, {"code": "forbidden"})

    def test_principal_van_andere_tenant_is_forbidden(self) -> None:
        request = self._request()
        force_authenticate(
            request,
            user=OvenScreenPrincipal(device_id=999, tenant_id=self.other_tenant.pk),
        )

        response = self.view(request)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data, {"code": "forbidden"})

    def test_alle_niet_get_methodes_geven_405(self) -> None:
        for method in ("post", "put", "patch", "delete", "head", "options"):
            with self.subTest(method=method):
                response = self.view(self._valid_request(method))
                self.assertEqual(response.status_code, 405)
                self.assertEqual(response.data, {"code": "method_not_allowed"})

    def test_planningslimiet_en_onverwachte_servicefout_geven_dezelfde_503(self) -> None:
        rendered_logs = ""
        for error in (ValueError("tenant geheim"), RuntimeError("order geheim")):
            with (
                self.subTest(error=type(error).__name__),
                patch(
                    "api.views.oven_screen.build_oven_screen_manifest",
                    side_effect=error,
                ),
                patch.object(logging.Logger, "_log") as log_call,
            ):
                response = self.view(self._valid_request())
                rendered_logs += repr(log_call.call_args_list)
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.data, {"code": "planning_unavailable"})
                self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertNotIn("tenant geheim", rendered_logs)
        self.assertNotIn("order geheim", rendered_logs)
        self.assertNotIn(self.issued.raw_secret, rendered_logs)

    @override_settings(RATELIMIT_ENABLE=True)
    def test_ip_rate_limit_blokkeert_na_dertig_gets(self) -> None:
        with patch(
            "api.views.oven_screen.build_oven_screen_manifest",
            return_value=self._minimal_manifest(),
        ):
            responses = [self.view(self._valid_request()) for _ in range(31)]

        self.assertEqual(responses[0].status_code, 200)
        self.assertEqual(responses[-1].status_code, 403)
        self.assertEqual(responses[-1].data, {"code": "forbidden"})

    def _minimal_manifest(self) -> dict[str, Any]:
        days = []
        for day in range(27, 31):
            days.append(
                {
                    "production_date": f"2026-08-{day}",
                    "fulfilment_date": f"2026-08-{day}",
                    "status": "open",
                    "total": 0,
                    "ordered": 0,
                    "stock": 0,
                    "order_count": 0,
                    "products": [],
                }
            )
        return {
            "schema_version": 1,
            "manifest_id": "1b89f5c8-344c-4f83-b41c-8dcf39c32874",
            "tenant_slug": self.tenant.slug,
            "generated_at": "2026-08-26T12:00:00Z",
            "timezone": "Europe/Amsterdam",
            "week_start": "2026-08-24",
            "week_end": "2026-08-31",
            "data_state": "current",
            "days": days,
            "warnings": [],
        }


class OvenScreenWeekRouteTests(LokaleApparatenAanMixin, FrozenTimeMixin, TwoTenantTestCase):
    FIXED_NOW = datetime(2026, 8, 26, 12, 0, 0)
    PATH = "/api/v1/oven-screen/week/"

    def setUp(self) -> None:
        super().setUp()
        self.issued = issue_oven_screen_credential(
            tenant=self.tenant,
            label="Oven route",
            actor=self.user,
        )
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            open_days=[4, 5, 6, 7],
            is_active=True,
        )
        self.host = f"backoffice.{self.TENANT_DOMAIN}"
        self.authorization = f"OvenScreen {self.issued.raw_secret}"

    def test_reverse_en_resolve_wijzen_naar_exact_een_v1_route(self) -> None:
        self.assertEqual(reverse("api:oven-screen-week"), self.PATH)
        match = resolve(self.PATH)
        self.assertIs(getattr(match.func, "cls", None), OvenScreenWeekView)
        self.assertEqual(match.url_name, "oven-screen-week")

        for alias in ("/api/oven-screen/week/", "/api/v2/oven-screen/week/"):
            with self.subTest(alias=alias), self.assertRaises(Resolver404):
                resolve(alias)

    def test_get_werkt_via_tenanthost_en_route(self) -> None:
        response = self.client.get(
            self.PATH,
            HTTP_HOST=self.host,
            HTTP_AUTHORIZATION=self.authorization,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["tenant_slug"], self.tenant.slug)
        self.assertEqual(response["Cache-Control"], "private, no-store")

    def test_mutatiemethodes_blijven_via_route_405(self) -> None:
        for method in ("post", "put", "patch", "delete"):
            with self.subTest(method=method):
                response = getattr(self.client, method)(
                    self.PATH,
                    HTTP_HOST=self.host,
                    HTTP_AUTHORIZATION=self.authorization,
                )
                self.assertEqual(response.status_code, 405)
                self.assertEqual(response.json(), {"code": "method_not_allowed"})

    def test_andere_authvormen_krijgen_via_route_geen_toegang(self) -> None:
        for authorization in (None, "Session fout", "Basic fout", "Bearer fout", "Token fout"):
            with self.subTest(authorization=authorization):
                if authorization is None:
                    response = self.client.get(self.PATH, HTTP_HOST=self.host)
                else:
                    response = self.client.get(
                        self.PATH,
                        HTTP_HOST=self.host,
                        HTTP_AUTHORIZATION=authorization,
                    )
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json(), {"code": "authentication_failed"})

    def test_onbekende_host_faalt_voor_de_view_met_404(self) -> None:
        response = self.client.get(
            self.PATH,
            HTTP_HOST="onbekend.example",
            HTTP_AUTHORIZATION=self.authorization,
        )

        self.assertEqual(response.status_code, 404)
