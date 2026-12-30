"""De weekroute levert op verzoek manifest versie 2 (ADR-0017)."""

from __future__ import annotations

from api.tests.test_oven_screen_view import OvenScreenWeekRouteTests


class OvenScreenWeekRouteV2Tests(OvenScreenWeekRouteTests):
    def _get(self, **query: str):  # type: ignore[no-untyped-def]
        return self.client.get(
            self.PATH, query, HTTP_HOST=self.host, HTTP_AUTHORIZATION=self.authorization
        )

    def test_zonder_parameter_blijft_het_versie_1(self) -> None:
        self.assertEqual(self._get().json()["schema_version"], 1)

    def test_versie_2_op_verzoek(self) -> None:
        antwoord = self._get(schema_version="2")
        self.assertEqual(antwoord.status_code, 200)
        self.assertEqual(antwoord.json()["schema_version"], 2)

    def test_onbekende_versie_geeft_een_kale_400(self) -> None:
        antwoord = self._get(schema_version="3")
        self.assertEqual(antwoord.status_code, 400)
        self.assertEqual(antwoord.json(), {"code": "invalid_request"})

    def test_versie_2_vraagt_dezelfde_credential(self) -> None:
        antwoord = self.client.get(self.PATH, {"schema_version": "2"}, HTTP_HOST=self.host)
        self.assertEqual(antwoord.status_code, 401)
