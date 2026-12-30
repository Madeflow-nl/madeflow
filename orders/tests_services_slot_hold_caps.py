"""Tijdsblok-holds begrensd per sessie en per IP (BakteamROOD okt 2026, B8)."""

from __future__ import annotations

from datetime import date, time
from unittest.mock import patch

from django.core.cache import cache
from rest_framework.test import APIClient

from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation
from orders.services import slot_hold

DAG = date(2026, 6, 8)
TIEN = time(10, 0)
ELF = time(11, 0)
IP = "203.0.113.7"


class SlotHoldCapTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")

    def _count(self, start: time) -> int:
        return slot_hold.active_holds_count(self.tenant, self.location, DAG, start)

    def test_nieuw_blok_laat_het_vorige_los(self) -> None:
        slot_hold.claim_hold(self.tenant, self.location, DAG, TIEN, "sessie-a")
        slot_hold.claim_hold(self.tenant, self.location, DAG, ELF, "sessie-a")
        self.assertEqual((self._count(TIEN), self._count(ELF)), (0, 1))

    def test_zelfde_blok_opnieuw_blijft_staan(self) -> None:
        slot_hold.claim_hold(self.tenant, self.location, DAG, TIEN, "sessie-a")
        self.assertTrue(slot_hold.claim_hold(self.tenant, self.location, DAG, TIEN, "sessie-a"))
        self.assertEqual(self._count(TIEN), 1)

    def test_ip_hooguit_drie_sessies(self) -> None:
        geclaimd = [
            slot_hold.claim_hold(self.tenant, self.location, DAG, TIEN, f"s{i}", client_ip=IP)
            for i in range(5)
        ]
        self.assertEqual(geclaimd, [True, True, True, False, False])
        self.assertEqual(self._count(TIEN), slot_hold.SLOT_HOLDS_PER_IP)
        # Een ander IP heeft eigen ruimte.
        self.assertTrue(
            slot_hold.claim_hold(
                self.tenant, self.location, DAG, TIEN, "ander", client_ip="198.51.100.9"
            )
        )

    def test_eigen_sessie_mag_van_blok_wisselen_bij_volle_ip(self) -> None:
        for i in range(3):
            slot_hold.claim_hold(self.tenant, self.location, DAG, TIEN, f"s{i}", client_ip=IP)
        self.assertTrue(
            slot_hold.claim_hold(self.tenant, self.location, DAG, ELF, "s0", client_ip=IP)
        )

    def test_ipv6_adressen_uit_een_64_delen_de_grens(self) -> None:
        geclaimd = [
            slot_hold.claim_hold(
                self.tenant, self.location, DAG, TIEN, f"s{i}", client_ip=f"2001:db8::{i + 1}"
            )
            for i in range(4)
        ]
        self.assertEqual(geclaimd, [True, True, True, False])

    def test_heartbeat_houdt_de_ip_grens_levend(self) -> None:
        # Holds die via de heartbeat blijven leven, blijven ook meetellen voor het IP.
        start = 1_000_000.0
        with patch("time.time", return_value=start):
            for i in range(3):
                slot_hold.claim_hold(self.tenant, self.location, DAG, TIEN, f"s{i}", client_ip=IP)
        with patch("time.time", return_value=start + 300):
            for i in range(3):
                self.assertTrue(
                    slot_hold.extend_hold(self.tenant, self.location, DAG, TIEN, f"s{i}")
                )
        with patch("time.time", return_value=start + 700):
            self.assertEqual(self._count(TIEN), 3)
            self.assertFalse(
                slot_hold.claim_hold(self.tenant, self.location, DAG, TIEN, "s9", client_ip=IP)
            )
            # Wisselen van blok laat het oude blok nog steeds los.
            slot_hold.claim_hold(self.tenant, self.location, DAG, ELF, "s0", client_ip=IP)
            self.assertEqual((self._count(TIEN), self._count(ELF)), (2, 1))

    def test_endpoint_geeft_429_boven_de_ip_grens(self) -> None:
        url = "/api/checkout-config/slot-hold/"
        body = {"location_id": self.location.pk, "date": DAG.isoformat(), "slot_start": "10:00"}
        statussen = [
            APIClient().post(url, body, format="json", HTTP_CF_CONNECTING_IP=IP).status_code
            for _ in range(4)
        ]
        self.assertEqual(statussen, [200, 200, 200, 429])
