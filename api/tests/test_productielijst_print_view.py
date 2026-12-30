"""Contracttests voor het productielijst-endpoint van de print-agent."""

from __future__ import annotations

from datetime import date, timedelta
from io import BytesIO
from typing import Any
from unittest.mock import patch

import pypdf
from django.urls import resolve, reverse

from api.tests.test_pakbon_print_view import PakbonPrintDagViewBase
from api.views.productielijst_print import ProductielijstPrintView
from orders.models import Order, PakbonPrintRun
from orders.services.pakbon_print_agent import revoke_pakbon_print_credential

PATH = "/api/v1/productielijst-print/"


class ProductielijstPrintViewTests(PakbonPrintDagViewBase):
    def setUp(self) -> None:
        super().setUp()
        self.view = ProductielijstPrintView.as_view()
        self.morgen = self.vandaag + timedelta(days=1)

    def _bakorder(self, bakdag: date | None = None, **overrides: Any) -> Order:
        """Order met een bakdag; de productielijst telt op ``production_date``."""
        dag = bakdag or self.vandaag
        return self._order(pickup_date=dag, production_date=dag, **overrides)

    def _get(self, query: str = "") -> Any:
        return self.view(self._valid_request(query=query))

    def _tekst(self, inhoud: bytes) -> str:
        return "\n".join(p.extract_text() for p in pypdf.PdfReader(BytesIO(inhoud)).pages)

    def test_route_wijst_naar_de_view(self) -> None:
        self.assertEqual(reverse("api:productielijst-print"), PATH)
        self.assertIs(getattr(resolve(PATH).func, "view_class", None), ProductielijstPrintView)

    def test_standaard_levert_vandaag_en_morgen_op_een_vel(self) -> None:
        self._bakorder()
        self._bakorder(self.morgen)

        response = self._get()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(
            response["Content-Disposition"],
            f'attachment; filename="productielijst-{self.vandaag.isoformat()}'
            f'-{self.morgen.isoformat()}.pdf"',
        )
        self.assertEqual(response["Cache-Control"], "private, no-store")
        reader = pypdf.PdfReader(BytesIO(response.content))
        self.assertEqual(len(reader.pages), 1)
        tekst = self._tekst(response.content)
        self.assertIn("Productielijst", tekst)
        self.assertIn("Brood", tekst)
        self.assertEqual(tekst.count("Besteld"), 2)

    def test_start_en_dagen_bepalen_de_periode(self) -> None:
        self._bakorder(self.morgen)

        response = self._get(f"?start={self.morgen.isoformat()}&dagen=1")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._tekst(response.content).count("Besteld"), 1)
        self.assertIn(f"productielijst-{self.morgen.isoformat()}", response["Content-Disposition"])

    def test_niets_te_bakken_geeft_204(self) -> None:
        response = self._get()
        response.render()

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")

    def test_er_wordt_geen_pakbon_run_geregistreerd(self) -> None:
        self._bakorder()

        self._get()

        self.assertFalse(PakbonPrintRun.objects.for_tenant(self.tenant).exists())

    def test_ongeldige_query_geeft_400(self) -> None:
        for query in ("?dagen=9", "?start=morgen"):
            with self.subTest(query=query):
                response = self._get(query)

                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.data["code"], "invalid_query")

    def test_zonder_fout_of_ingetrokken_token_geeft_401(self) -> None:
        self._bakorder()
        zonder = self.view(self._request())
        fout = self.view(self._request(authorization="PakbonPrintAgent pba_" + "x" * 43))
        revoke_pakbon_print_credential(tenant=self.tenant, agent_id=self.issued.agent.pk)
        ingetrokken = self.view(self._valid_request())

        for response in (zonder, fout, ingetrokken):
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.data, {"code": "authentication_failed"})

    def test_token_van_een_andere_bakkerij_geeft_401(self) -> None:
        self._bakorder()

        response = self.view(self._valid_request(other_tenant=True))

        self.assertEqual(response.status_code, 401)

    def test_orders_van_een_andere_bakkerij_staan_er_niet_op(self) -> None:
        self._bakorder(tenant=self.other_tenant)

        response = self._get()

        self.assertEqual(response.status_code, 204)

    def test_alleen_get(self) -> None:
        response = self.view(self._valid_request("post"))

        self.assertEqual(response.status_code, 405)

    def test_bouwfout_geeft_503_zonder_details(self) -> None:
        self._bakorder()

        with (
            patch(
                "api.views.productielijst_print.generate_productielijst_pdf",
                side_effect=RuntimeError("kapot"),
            ),
            self.assertLogs("api.views.productielijst_print", level="ERROR"),
        ):
            response = self._get()

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data, {"code": "productielijst_unavailable"})
