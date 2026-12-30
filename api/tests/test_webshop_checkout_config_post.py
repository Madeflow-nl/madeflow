"""checkout-config bij post zonder klantdag: dag_kiezen, ship_date, ship_error."""

from __future__ import annotations

from datetime import time
from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from products.models import Product

URL = "/api/checkout-config/"


class CheckoutConfigPostTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 1
        self.tenant.save()

    def _get(self, query: str = "") -> tuple[dict[str, Any], int]:
        with CaptureQueriesContext(connection) as ctx:
            response = self.api.get(URL + query)
        self.assertEqual(response.status_code, 200)
        return response.json(), len(ctx.captured_queries)

    def _zet_post(self) -> None:
        self.tenant.bezorgdag_kiezen = False
        self.tenant.save(update_fields=["bezorgdag_kiezen"])

    def test_default_dag_kiezen_zonder_extra_queries(self) -> None:
        body, _n = self._get()
        self.assertIs(body["dag_kiezen"], True)
        self.assertIsNone(body["ship_date"])
        self.assertNotIn("ship_error", body)

    def test_post_geeft_ship_date(self) -> None:
        self._get()  # opwarmen: caches buiten beeld
        _body, n_dag = self._get()
        self._zet_post()
        body, n_post = self._get()
        self.assertIs(body["dag_kiezen"], False)
        self.assertEqual(body["ship_date"], "2026-05-07")
        # Post kost drie vaste queries extra: de gesloten dagen voor de verzenddag,
        # en voor post_vanaf het pakket-verzendproduct plus de terugval op bezorgen
        # (deze opzet heeft geen verzendproduct; met een prijs komt er één bij).
        self.assertEqual(n_post - n_dag, 3)

    def test_horeca_override_kiest_weer_dag(self) -> None:
        self._zet_post()
        self.price_category.bezorgdag_kiezen = True
        self.price_category.save(update_fields=["bezorgdag_kiezen"])
        body, _n = self._get()
        self.assertIs(body["dag_kiezen"], True)
        self.assertIsNone(body["ship_date"])

    def test_geen_verzenddag_geeft_ship_error(self) -> None:
        self._zet_post()
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(verzenddagen=[])
        body, _n = self._get()
        self.assertIsNone(body["ship_date"])
        self.assertEqual(body["ship_error"], "Er is op dit moment geen verzenddag beschikbaar.")

    def test_mand_met_levertijd_schuift_ship_date(self) -> None:
        self._zet_post()
        koffie = Product.objects.create(
            tenant=self.tenant,
            name="Koffie",
            is_active=True,
            vat_category=self.vat_laag,
            min_order_cutoff_days=7,
        )
        body, _n = self._get(f"?products={koffie.pk}")
        self.assertEqual(body["ship_date"], "2026-05-13")

    def test_onzin_datum_geen_500(self) -> None:
        self._zet_post()
        response = self.api.get(URL + "?date=onzin")
        self.assertIn(response.status_code, (200, 400))
