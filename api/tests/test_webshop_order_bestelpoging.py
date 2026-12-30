"""De checkout legt elke weigering vast als bestelpoging (plan klant-tijdlijn, COMMIT_3)."""

from __future__ import annotations

import datetime
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.exceptions import ValidationError

from api.tests._base import OrderCreateEndpointTestBase
from api.turnstile import TURNSTILE_FAILED_MESSAGE
from core.models import ActivityLog
from orders.services.capacity_error import CapacityError, CapacityProblem
from orders.services.slot_capacity import SlotFullError
from orders.services.webshop_checkout import CheckoutValidationError

URL = "/api/orders/"
BROWSER = {
    "HTTP_ORIGIN": "http://testserver",
    "HTTP_USER_AGENT": "Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 Safari/605.1.15",
}
PLACE = "api.views.webshop_order.place_webshop_order"


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class CheckoutLegtBestelpogingVastTests(OrderCreateEndpointTestBase):
    """Per weigerpunt precies één poging met de juiste reden; succes legt niets vast."""

    def _post(self, data: dict[str, Any] | None = None) -> Any:
        return self.client.post(
            URL,
            data or self._pickup_order_data(),
            format="json",
            HTTP_ORIGIN=BROWSER["HTTP_ORIGIN"],
            HTTP_USER_AGENT=BROWSER["HTTP_USER_AGENT"],
        )

    def _enige_poging(self) -> ActivityLog:
        pogingen: list[ActivityLog] = list(
            ActivityLog.objects.filter(action__startswith="bestelpoging_")
        )
        self.assertEqual(len(pogingen), 1)
        return pogingen[0]

    def test_serializer_fout_van_een_gast_telt_alleen(self, _ts: MagicMock) -> None:
        data = self._pickup_order_data()
        del data["customer_email"]
        resp = self._post(data)
        self.assertEqual(resp.status_code, 400)
        poging = self._enige_poging()
        self.assertEqual(poging.action, "bestelpoging_bot")
        self.assertEqual(poging.changes, {"reden": "validatie"})

    def test_serializer_fout_van_bekende_klant_hangt_aan_de_klant(self, _ts: MagicMock) -> None:
        """Een bedrijfsregel in de serializer (bv. vol tijdsblok) mag een klant niet wegfilteren."""
        data = self._pickup_order_data()
        data["customer_email"] = self.existing_customer.email
        data["pickup_time_start"] = "14:00"  # geen tijdsblok om 14:00
        resp = self._post(data)
        self.assertEqual(resp.status_code, 400)
        poging = self._enige_poging()
        self.assertEqual(poging.action, "bestelpoging_geweigerd")
        self.assertEqual(poging.target_id, self.existing_customer.pk)
        self.assertEqual(poging.changes["reden"], "validatie")
        self.assertEqual(poging.changes["email"], self.existing_customer.email)
        self.assertTrue(poging.changes["melding"])
        self.assertNotIn("regels", poging.changes)  # afgekeurde invoer: geen mandje

    def test_ongeldig_emailadres_wordt_niet_gebruikt(self, _ts: MagicMock) -> None:
        data = self._pickup_order_data()
        data["customer_email"] = "geen-mail"
        self._post(data)
        self.assertEqual(self._enige_poging().action, "bestelpoging_bot")

    def test_botcontrole_403_wordt_vastgelegd(self, ts: MagicMock) -> None:
        ts.return_value = False
        resp = self._post()
        self.assertEqual(resp.status_code, 403)
        poging = self._enige_poging()
        self.assertEqual(poging.action, "bestelpoging_geweigerd")
        self.assertEqual(poging.target_type, "bestelpoging")
        self.assertEqual(poging.changes["reden"], "botcontrole")
        self.assertEqual(poging.changes["melding"], TURNSTILE_FAILED_MESSAGE)
        self.assertEqual(poging.changes["regels"], [{"product_id": self.product.pk, "aantal": 2}])

    def test_botcontrole_bij_bekende_klant_hangt_aan_de_klant(self, ts: MagicMock) -> None:
        ts.return_value = False
        data = self._pickup_order_data()
        data["customer_email"] = self.existing_customer.email
        self._post(data)
        poging = self._enige_poging()
        self.assertEqual(poging.target_type, "customer")
        self.assertEqual(poging.target_id, self.existing_customer.pk)

    def test_checkout_validatie_wordt_vastgelegd(self, _ts: MagicMock) -> None:
        with patch(PLACE, side_effect=CheckoutValidationError("Betaalwijze kan niet.", 400)):
            resp = self._post()
        self.assertEqual(resp.json(), {"error": "Betaalwijze kan niet."})
        poging = self._enige_poging()
        self.assertEqual(poging.changes["reden"], "validatie")
        self.assertEqual(poging.changes["melding"], "Betaalwijze kan niet.")

    def test_replay_validatie_wordt_vastgelegd(self, _ts: MagicMock) -> None:
        with patch(
            "api.views.webshop_order.replay_webshop_order",
            side_effect=CheckoutValidationError("Ongeldige herhaalintentie.", 400),
        ):
            resp = self._post()
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self._enige_poging().changes["reden"], "validatie")

    def test_tijdslot_vol_wordt_vastgelegd(self, _ts: MagicMock) -> None:
        exc = SlotFullError(start_time=datetime.time(10, 0), end_time=datetime.time(11, 0))
        with patch(PLACE, side_effect=exc):
            resp = self._post()
        self.assertEqual(resp.status_code, 400)
        self.assertIn("pickup_time_start", resp.json())
        poging = self._enige_poging()
        self.assertEqual(poging.changes["reden"], "tijdslot_vol")
        self.assertIn("10:00-11:00", poging.changes["melding"])

    def test_capaciteit_wordt_vastgelegd(self, _ts: MagicMock) -> None:
        probleem = CapacityProblem(
            product_id=self.product.pk,
            product_name="Brood",
            requested=2,
            available=0,
            fulfilment_date=datetime.date(2026, 10, 10),
        )
        with patch(PLACE, side_effect=CapacityError([probleem])):
            resp = self._post()
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self._enige_poging().changes["reden"], "capaciteit")

    def test_overige_valueerror_en_validationerror_zijn_validatie(self, _ts: MagicMock) -> None:
        for fout in (ValueError("Het minimale bestelbedrag is 10."), ValidationError("Nee.")):
            ActivityLog.objects.all().delete()
            with self.subTest(fout=type(fout).__name__), patch(PLACE, side_effect=fout):
                self.assertEqual(self._post().status_code, 400)
                self.assertEqual(self._enige_poging().changes["reden"], "validatie")

    def test_geslaagde_bestelling_legt_niets_vast(self, _ts: MagicMock) -> None:
        resp = self._post()
        self.assertEqual(resp.status_code, 201)
        self.assertFalse(ActivityLog.objects.filter(action__startswith="bestelpoging_").exists())

    def test_idempotency_replay_legt_niets_vast(self, _ts: MagicMock) -> None:
        data = self._pickup_order_data()
        data["idempotency_key"] = "6f1c9a52-7d2e-4f0b-9a1e-3c5b8d7e2f10"
        self.assertEqual(self._post(data).status_code, 201)
        self.assertEqual(self._post(data).status_code, 200)
        self.assertFalse(ActivityLog.objects.filter(action__startswith="bestelpoging_").exists())

    def test_falend_loggen_laat_de_response_gelijk(self, ts: MagicMock) -> None:
        ts.return_value = False
        with patch(
            "orders.services.bestelpoging_log.log_activity", side_effect=RuntimeError("db weg")
        ):
            resp = self._post()
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()["error"], TURNSTILE_FAILED_MESSAGE)
