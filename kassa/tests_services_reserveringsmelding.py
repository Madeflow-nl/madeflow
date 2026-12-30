"""Kassamelding voor reserveer direct: ophalen, wegklikken en wie het mag zien."""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from kassa.services.reserveringsmelding import (
    MeldingNietGevonden,
    kassa_meldingen,
    markeer_gezien,
)
from production.models import OnlineReservering, ReserveringUitkomst
from production.tests.test_services_reserveer_vandaag import ReserveerOpzet

MELDINGEN = "/api/reserveringen/meldingen/"
GEZIEN = "/api/reserveringen/gezien/"


@override_settings(ALLOWED_HOSTS=["*"])
class ReserveringsmeldingTests(ReserveerOpzet):
    def setUp(self) -> None:
        super().setUp()
        TenantRoutingMiddleware.invalidate_cache()
        self.kassa_host = f"kassa.{self.TENANT_DOMAIN}"
        self.cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.kassa = Client()
        self.kassa.login(username="kassa1", password="pw")  # noqa: S106

    def _reservering(self, uitkomst: str) -> OnlineReservering:
        order = self._reserveer({self.brood.pk: 1}).order
        reservering: OnlineReservering = order.online_reservering
        reservering.uitkomst = uitkomst
        reservering.save(update_fields=["uitkomst"])
        return reservering

    def _get(self, client: Client | None = None, host: str | None = None) -> Any:
        return (client or self.kassa).get(MELDINGEN, HTTP_HOST=host or self.kassa_host)

    def _gezien(self, reservering_id: int, client: Client | None = None) -> Any:
        return (client or self.kassa).post(
            GEZIEN,
            data=json.dumps({"reservering_id": reservering_id}),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

    def test_betaald_en_op_verschijnen_vastgelegd_niet(self) -> None:
        betaald = self._reservering(ReserveringUitkomst.BETAALD)
        self._reservering(ReserveringUitkomst.VASTGELEGD)
        meldingen = self._get().json()["meldingen"]
        self.assertEqual([m["id"] for m in meldingen], [betaald.pk])
        melding = meldingen[0]
        self.assertEqual(melding["soort"], "betaald")
        self.assertEqual(melding["regels"], [{"aantal": 1, "naam": "Desem"}])
        self.assertEqual(melding["ophalen_voor"], "17:00")

    def test_op_heet_soort_op(self) -> None:
        self._reservering(ReserveringUitkomst.TERUGBETAALD)
        self.assertEqual(kassa_meldingen(self.tenant)[0]["soort"], "op")

    def test_gezien_haalt_melding_weg_en_is_idempotent(self) -> None:
        reservering = self._reservering(ReserveringUitkomst.BETAALD)
        self.assertEqual(self._gezien(reservering.pk).status_code, 200)
        self.assertEqual(self._gezien(reservering.pk).status_code, 200)
        reservering.refresh_from_db()
        self.assertEqual(reservering.kassa_gezien_door, self.cashier)
        self.assertEqual(self._get().json()["meldingen"], [])

    def test_ongeldig_verzoek_geeft_400(self) -> None:
        antwoord = self.kassa.post(
            GEZIEN, data="geen json", content_type="application/json", HTTP_HOST=self.kassa_host
        )
        self.assertEqual(antwoord.status_code, 400)
        self.assertEqual(self._gezien(0).status_code, 400)

    def test_anoniem_wordt_naar_login_gestuurd(self) -> None:
        self.assertEqual(self._get(Client()).status_code, 302)

    def test_andere_bakkerij_ziet_en_raakt_niets(self) -> None:
        reservering = self._reservering(ReserveringUitkomst.BETAALD)
        with self.assertRaises(MeldingNietGevonden):
            markeer_gezien(self.other_tenant, reservering.pk, None)
        self.assertEqual(kassa_meldingen(self.other_tenant), [])
        vreemd = User.objects.create_user(username="kassa2", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=vreemd, tenant=self.other_tenant, role=TenantStaff.ROLE_CASHIER
        )
        client = Client()
        client.login(username="kassa2", password="pw")  # noqa: S106
        self.assertEqual(self._get(client).status_code, 403)
        self.assertEqual(self._gezien(reservering.pk, client).status_code, 403)

    def test_vast_aantal_queries_ongeacht_het_aantal_meldingen(self) -> None:
        self.brood = self._brood("Rogge", ligt_er=9)
        for _ in range(3):
            self._reservering(ReserveringUitkomst.BETAALD)
        # reserveringen, regels, producten, winkellocatie
        with self.assertNumQueries(4):
            self.assertEqual(len(kassa_meldingen(self.tenant)), 3)

    def test_kassascherm_laadt_het_meldingsvenster(self) -> None:
        html = self.kassa.get("/", HTTP_HOST=self.kassa_host).content.decode()
        self.assertIn('id="reservering-melding"', html)
        self.assertIn(f'data-url="{MELDINGEN}"', html)
        self.assertIn("js/kassa/reserveringsmelding.js", html)

    def test_melding_toont_wat_de_klant_typte_niet_het_oude_klantrecord(self) -> None:
        # Koude blik 15 nov, bevinding 7: een bekend klantrecord wordt nooit aangepast.
        from customers.models import Customer

        Customer.objects.create(
            tenant=self.tenant, name="Oude Naam", email="klant@voorbeeld.nl", phone=""
        )
        self._reservering(ReserveringUitkomst.BETAALD)
        (melding,) = kassa_meldingen(self.tenant)
        self.assertEqual((melding["naam"], melding["telefoon"]), ("Test Klant", "0612345678"))
