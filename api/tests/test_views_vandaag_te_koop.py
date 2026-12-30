"""De openbare route "vandaag nog te koop": zonder inlog, zonder lekken."""

from __future__ import annotations

from unittest import mock

from django.core.cache import cache
from django.test import Client

from products.tests.test_services_prepared_layer import _Base

URL = "/api/winkel/vandaag/"
STAND = {
    "zichtbaar": True,
    "bijgewerkt": "2026-05-07T10:42:00+02:00",
    "sluit_om": "13:00",
    "broden": [{"naam": "Proefbrood", "vrij": 8, "foto": None}],
    "whatsapp": None,
    "telefoon": None,
    "bestel_url": "https://example.test/",
    "bestel_dag": "zondag",
}


class VandaagTeKoopViewTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.bezoeker = Client()
        self.host = self.TENANT_DOMAIN

    def test_zonder_inlog_bereikbaar_en_standaard_onzichtbaar(self) -> None:
        antwoord = self.bezoeker.get(URL, HTTP_HOST=self.host)
        self.assertEqual(antwoord.status_code, 200)
        self.assertEqual(antwoord.json(), {"zichtbaar": False})
        self.assertEqual(antwoord["Cache-Control"], "public, max-age=30")

    def test_geeft_door_wat_de_service_zichtbaar_maakt(self) -> None:
        with mock.patch("api.views.vandaag_te_koop.vandaag_te_koop", return_value=STAND) as service:
            antwoord = self.bezoeker.get(URL, HTTP_HOST=self.host)
        service.assert_called_once_with(self.tenant)
        self.assertEqual(antwoord.json(), STAND)

    def test_cors_alleen_voor_het_eigen_hoofddomein(self) -> None:
        eigen = f"https://{self.TENANT_DOMAIN}"
        goed = self.bezoeker.get(URL, HTTP_HOST=self.host, HTTP_ORIGIN=eigen)
        self.assertEqual(goed["Access-Control-Allow-Origin"], eigen)
        vreemd = self.bezoeker.get(URL, HTTP_HOST=self.host, HTTP_ORIGIN="https://kwaad.example")
        self.assertNotIn("Access-Control-Allow-Origin", vreemd)

    def test_alleen_get(self) -> None:
        self.assertEqual(self.bezoeker.post(URL, HTTP_HOST=self.host).status_code, 405)
