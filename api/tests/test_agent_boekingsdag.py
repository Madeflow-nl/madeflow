"""HTTP-routes van de websitesleutel: scope, tenant, 200/409 (workshopbon, 14 dec 2026)."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from django.test import override_settings
from rest_framework.test import APIClient

from api.forms import AgentSleutelForm
from api.models import AgentScope
from api.services.agent_token import geef_uit
from api.tests.agent_boekingsdag_basis import BASIS, SCOPE, _Basis, _zondag
from core.models import Tenant
from products.models import DailyCapacityOverride, Product


@override_settings(AGENT_API_ENABLED=True)
class BoekingsdagApiTests(_Basis):
    def _get(self, geheim: str, **params: Any) -> Any:
        return APIClient().get(BASIS, params, HTTP_AUTHORIZATION=f"Agent {geheim}")

    def _post(self, geheim: str, data: dict[str, Any]) -> Any:
        return APIClient().post(
            BASIS + "dicht/", data, format="json", HTTP_AUTHORIZATION=f"Agent {geheim}"
        )

    def test_lezen_en_dichtzetten_via_http(self) -> None:
        z = _zondag(2)
        geheim = self.uitgegeven.geheim

        lees = self._get(geheim, product_id=self.workshop.pk, van=z, tot=z)
        dicht = self._post(
            geheim, {"product_id": self.workshop.pk, "datum": z, "reden": "Workshopbon KRS-1"}
        )
        nog_eens = self._post(
            geheim, {"product_id": self.workshop.pk, "datum": z, "reden": "Workshopbon KRS-2"}
        )

        self.assertEqual(lees.status_code, 200, lees.content)
        self.assertEqual(lees.json()["vrij"], [z.isoformat()])
        self.assertEqual(dicht.status_code, 200, dicht.content)
        self.assertEqual(
            dicht.json(), {"product_id": self.workshop.pk, "datum": z.isoformat(), "dicht": True}
        )
        self.assertEqual(nog_eens.status_code, 409)
        self.assertEqual(dicht["Cache-Control"], "no-store")

    def test_webshop_tegelijk_geeft_409_met_reden(self) -> None:
        z = _zondag(2)

        with patch(
            "api.services.agent_boekingsdag.time.sleep", side_effect=lambda _s: self.boek_webshop(z)
        ):
            resp = self._post(
                self.uitgegeven.geheim,
                {"product_id": self.workshop.pk, "datum": z, "reden": "Workshopbon KRS-1"},
            )

        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["reden"], "webshop_tegelijk")

    def test_andere_sleutel_krijgt_403(self) -> None:
        bestel = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Claude laptop",
            scopes=[AgentScope.BESTELLINGEN_LEZEN.value],
            dagen=30,
        ).geheim

        resp = self._post(
            bestel, {"product_id": self.workshop.pk, "datum": _zondag(2), "reden": "Workshopbon x"}
        )

        self.assertEqual(resp.status_code, 403)
        self.assertFalse(DailyCapacityOverride.objects.exists())

    def test_websitesleutel_ziet_geen_bestellingen(self) -> None:
        resp = APIClient().get(
            "/api/v1/agent/bestellingen/",
            {"tekst": "Korenschoof"},
            HTTP_AUTHORIZATION=f"Agent {self.uitgegeven.geheim}",
        )

        self.assertEqual(resp.status_code, 403)

    def test_zonder_sleutel_401(self) -> None:
        resp = APIClient().get(
            BASIS, {"product_id": self.workshop.pk, "van": _zondag(1), "tot": _zondag(2)}
        )

        self.assertEqual(resp.status_code, 401)

    def test_reden_met_mailadres_wordt_geweigerd(self) -> None:
        resp = self._post(
            self.uitgegeven.geheim,
            {"product_id": self.workshop.pk, "datum": _zondag(2), "reden": "iemand@example.org"},
        )

        self.assertEqual(resp.status_code, 400)


class WebsitesleutelApartTests(_Basis):
    def test_websitesleutel_met_ander_recht_wordt_geweigerd(self) -> None:
        with self.assertRaisesMessage(ValueError, "aparte sleutel"):
            geef_uit(
                tenant=self.tenant,
                door=self.user,
                label="Te breed",
                scopes=[SCOPE, AgentScope.BESTELLINGEN_LEZEN.value],
                dagen=90,
                boekingsproduct_id=self.workshop.pk,
            )

    def test_formulier_weigert_websitesleutel_met_ander_recht(self) -> None:
        form = AgentSleutelForm(
            data={
                "label": "x",
                "scopes": [SCOPE, AgentScope.BEHEER.value],
                "dagen": 90,
                "code": "123456",
            }
        )

        self.assertFalse(form.is_valid())
        self.assertIn("aparte sleutel", str(form.errors))

    def test_formulier_accepteert_websitesleutel_alleen(self) -> None:
        form = AgentSleutelForm(
            data={
                "label": "Website",
                "scopes": [SCOPE],
                "dagen": 90,
                "code": "123456",
                "boekingsproduct": self.workshop.pk,
            }
        )

        self.assertTrue(form.is_valid(), form.errors)

    def test_formulier_eist_een_boekingsproduct(self) -> None:
        form = AgentSleutelForm(
            data={"label": "Website", "scopes": [SCOPE], "dagen": 90, "code": "123456"}
        )

        self.assertFalse(form.is_valid())
        self.assertIn("boekingsproduct", str(form.errors))

    def test_websitesleutel_zonder_of_met_gewoon_product_wordt_geweigerd(self) -> None:
        brood = Product.objects.create(tenant=self.tenant, name="Brood", is_active=True)
        for product_id in (None, brood.pk):
            with self.assertRaisesMessage(ValueError, "boekingsproduct"):
                geef_uit(
                    tenant=self.tenant,
                    door=self.user,
                    label=f"Website {product_id}",
                    scopes=[SCOPE],
                    dagen=90,
                    boekingsproduct_id=product_id,
                )

    def test_boekingsproduct_van_andere_tenant_wordt_geweigerd(self) -> None:
        ander = Tenant.objects.create(name="Andere bakkerij", slug="andere-websitesleutel")
        vreemd = Product.objects.create(
            tenant=ander, name="Workshop", is_active=True, is_boeking=True
        )

        with self.assertRaisesMessage(ValueError, "boekingsproduct"):
            geef_uit(
                tenant=self.tenant,
                door=self.user,
                label="Website vreemd",
                scopes=[SCOPE],
                dagen=90,
                boekingsproduct_id=vreemd.pk,
            )

    def test_kaart_toont_de_productkeuze(self) -> None:
        from api.views.agent_kaart import _boekingsproducten

        self.assertEqual(_boekingsproducten(self.tenant), [(self.workshop.pk, "Privéworkshop")])
