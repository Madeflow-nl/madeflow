"""Endpoint-tests voor het scherm "Winkelvoorraad nu": wie mag erbij en wat krijgt hij."""

from __future__ import annotations

from rest_framework.test import APIClient

from core.models import TenantStaff
from core.test_base import WinkelvoorraadAanMixin
from production.models import StockProduction
from products.tests.test_services_prepared_layer import WOENSDAG, _Base

URL = "/api/v1/winkelstand/"


class WinkelstandEndpointTests(WinkelvoorraadAanMixin, _Base):
    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)
        self._extra(WOENSDAG, 6)

    def test_niet_ingelogd_wordt_geweigerd(self) -> None:
        self.assertIn(APIClient().get(URL).status_code, (401, 403))

    def test_ingelogde_medewerker_krijgt_de_stand(self) -> None:
        antwoord = self.api.get(URL)
        self.assertEqual(antwoord.status_code, 200)
        self.assertEqual(
            set(antwoord.data),
            {"dag", "bijgewerkt", "winkel", "wekker_gemeld", "broden", "bereidingen"},
        )
        self.assertEqual(antwoord.data["broden"][0]["vrij"], 6)

    def test_kassamedewerker_mag_het_scherm_zien(self) -> None:
        self.staff.role = TenantStaff.ROLE_CASHIER
        self.staff.save(update_fields=["role"])
        self.assertEqual(self.api.get(URL).status_code, 200)

    def test_gebruiker_van_andere_bakkerij_ziet_deze_stand_niet(self) -> None:
        vreemd = APIClient()
        vreemd.force_authenticate(user=self.other_user)
        antwoord = vreemd.get(URL, HTTP_HOST=self.OTHER_DOMAIN)
        if antwoord.status_code == 200:
            self.assertEqual(antwoord.data["broden"], [])
        else:
            self.assertIn(antwoord.status_code, (401, 403, 404))

    def test_dag_meegeven_en_ongeldige_dag(self) -> None:
        self.assertEqual(self.api.get(URL, {"dag": "2026-05-07"}).data["broden"], [])
        self.assertEqual(self.api.get(URL, {"dag": "2027-01-01"}).status_code, 400)

    def test_vast_aantal_queries_ongeacht_het_aantal_broden(self) -> None:
        self.api.get(URL)  # eerste lezer legt vast en warmt caches
        with self.assertNumQueries(self._queries()):
            self.api.get(URL)
        for i in range(8):
            brood = self._product(f"Brood {i}")
            StockProduction.objects.create(
                tenant=self.tenant, product=brood, production_date=WOENSDAG, quantity=3
            )
        with self.assertNumQueries(self._queries()):
            self.assertEqual(len(self.api.get(URL).data["broden"]), 9)

    def _queries(self) -> int:
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        if not hasattr(self, "_aantal"):
            with CaptureQueriesContext(connection) as gevangen:
                self.api.get(URL)
            self._aantal = len(gevangen)
        return self._aantal
