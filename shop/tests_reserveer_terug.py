"""Reserveer direct: terugkeerpagina na Mollie en de statuscheck die niets lekt."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any
from unittest import mock

from django.core.cache import cache
from django.test import override_settings

from orders.models import Order
from production.tests.test_services_reserveer_vandaag import ReserveerOpzet
from shop.tests_reserveer_views import SERVICE

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse as Antwoord


@override_settings(ROOT_URLCONF="shop.urls")
class ReserveerTerugTests(ReserveerOpzet):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.host = self.TENANT_DOMAIN

    def _get(self, url: str) -> Antwoord:
        return self.client.get(url, HTTP_HOST=self.host)

    def _order(self) -> tuple[Order, str]:
        gemaakt: dict[str, Any] = {}

        def terug(token: str) -> str:
            gemaakt["token"] = token
            return token

        with mock.patch(SERVICE) as service:
            service.return_value.create_payment.return_value = (None, "https://mollie.test/pay")
            from production.services.reserveer_vandaag import Klant, reserveer_vandaag

            resultaat = reserveer_vandaag(
                self.tenant,
                {self.brood.pk: 1},
                Klant("Test Klant", "klant@voorbeeld.nl", "0612345678"),
                idempotency_key=str(uuid.uuid4()),
                terug_url=terug,
                webhook_url="https://x.test/",
            )
        return resultaat.order, gemaakt["token"]

    def test_terugkeer_wacht_en_status_lekt_niets(self) -> None:
        order, token = self._order()
        with mock.patch("shop.views.reserveer._vraag_mollie"):
            antwoord = self._get(f"/vandaag/reserveer/terug/{token}/")
        self.assertContains(antwoord, "We checken je betaling")
        status = self._get(f"/vandaag/reserveer/status/{token}/")
        self.assertEqual(status.json(), {"uitkomst": "wachten"})
        self.assertNotIn("klant@voorbeeld.nl", status.content.decode())

    def test_terugkeer_na_betaling_toont_klaar(self) -> None:
        order, token = self._order()
        Order.objects.filter(pk=order.pk).update(status="processing")
        antwoord = self._get(f"/vandaag/reserveer/terug/{token}/")
        self.assertContains(antwoord, "Je brood ligt klaar")
        self.assertContains(antwoord, "Ophalen vandaag in de winkel · woensdag 6 mei")

    def test_onbekende_of_andere_bakkerij_token_geeft_404(self) -> None:
        _order, token = self._order()
        self.other_tenant.vandaag_reserveren = True
        self.other_tenant.vandaag_te_koop_publiek = True
        self.other_tenant.save(update_fields=["vandaag_reserveren", "vandaag_te_koop_publiek"])
        self.assertEqual(self._get("/vandaag/reserveer/status/onzin/").status_code, 404)
        vreemd = self.client.get(f"/vandaag/reserveer/status/{token}/", HTTP_HOST=self.OTHER_DOMAIN)
        self.assertEqual(vreemd.status_code, 404)
