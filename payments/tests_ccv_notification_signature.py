"""De handtekening van een CCV-notificatie controleren (CCV_4d).

Notificaties en sleutels komen uit de nagebootste CCV: het sleutelpaar ontstaat per test.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from django.core.cache import cache
from django.test import SimpleTestCase

from payments.ccv_client import CcvClient
from payments.ccv_fake import FakeCcv, FakeNotification
from payments.ccv_notifications import verify_notification
from payments.ccv_wire import CcvError, CcvResponse, CcvTransportError

_SLEUTEL = "t_nepsleutel-voor-de-handtekeningtest"  # noqa: S105
_START = datetime(2026, 11, 23, 9, 0, tzinfo=UTC)
_ADRES = "https://kassa.handtekening.example/api/ccv/notificatie/"


class _MetNotificatie(SimpleTestCase):
    def setUp(self) -> None:
        cache.clear()
        self.addCleanup(cache.clear)
        self.ccv = FakeCcv(_SLEUTEL, start=_START)
        self.client_ccv = CcvClient(_SLEUTEL, transport=self.ccv)
        self.melding = self.notificatie(self.ccv, self.client_ccv)
        self.ccv.requests.clear()

    def notificatie(self, ccv: FakeCcv, client: CcvClient) -> FakeNotification:
        client.start_terminal_payment(
            amount=Decimal("9.00"),
            idempotency_reference=str(uuid4()),
            terminal_id="T-0001",
            notification_url=_ADRES,
        )
        (melding,) = ccv.pending_notifications()
        return melding

    def geldig(self, melding: FakeNotification | None = None, **koppen: Any) -> bool:
        melding = melding or self.melding
        return verify_notification(
            melding.body, {**melding.headers, **koppen}, client=self.client_ccv
        )

    def sleutelset_opgehaald(self) -> int:
        return [pad for _, pad in self.ccv.requests].count("/notifications/jwk")


class HandtekeningTests(_MetNotificatie):
    def test_notificatie_van_ccv_is_geldig(self) -> None:
        self.assertIs(self.geldig(), True)

    def test_koppen_worden_ongeacht_hoofdletters_gevonden(self) -> None:
        koppen = {naam.lower(): waarde for naam, waarde in self.melding.headers.items()}

        self.assertIs(verify_notification(self.melding.body, koppen, client=self.client_ccv), True)

    def test_gewijzigde_inhoud_is_ongeldig(self) -> None:
        vervalst = FakeNotification(
            url=self.melding.url,
            body=self.melding.body.replace(b"TerminalMessageUpdate", b"StatusChanged"),
            headers=self.melding.headers,
        )

        self.assertIs(self.geldig(vervalst), False)

    def test_notificatie_van_een_andere_ondertekenaar_is_ongeldig(self) -> None:
        andere = FakeCcv(_SLEUTEL, start=_START)
        vreemd = self.notificatie(andere, CcvClient(_SLEUTEL, transport=andere))

        self.assertIs(self.geldig(vreemd), False)

    def test_ontbrekende_of_lege_onderdelen_zijn_ongeldig(self) -> None:
        self.assertIs(self.geldig(Signature=""), False)
        self.assertIs(self.geldig(JWKkeyId=""), False)
        zonder_koppen = FakeNotification(url=_ADRES, body=self.melding.body, headers={})
        self.assertIs(self.geldig(zonder_koppen), False)
        leeg = FakeNotification(url=_ADRES, body=b"", headers=self.melding.headers)
        self.assertIs(self.geldig(leeg), False)

    def test_kapotte_handtekening_is_ongeldig_zonder_uitzondering(self) -> None:
        for handtekening in ("geen base64 !!", "AAAA", base64.b64encode(b"\x00" * 64).decode()):
            with self.subTest(handtekening=handtekening):
                self.assertIs(self.geldig(Signature=handtekening), False)

    def test_beide_vormen_en_beide_alfabetten_worden_gelezen(self) -> None:
        """De vorm staat pas vast met de simulator: R en S aaneen, of DER."""
        kaal = base64.b64decode(self.melding.headers["Signature"])
        der = encode_dss_signature(
            int.from_bytes(kaal[:32], "big"), int.from_bytes(kaal[32:], "big")
        )
        vormen = {
            "aaneen, gewoon": base64.b64encode(kaal).decode(),
            "aaneen, url-veilig zonder opvulling": base64.urlsafe_b64encode(kaal)
            .decode()
            .rstrip("="),
            "DER, gewoon": base64.b64encode(der).decode(),
            "DER, url-veilig zonder opvulling": base64.urlsafe_b64encode(der).decode().rstrip("="),
        }
        for naam, handtekening in vormen.items():
            with self.subTest(vorm=naam):
                self.assertIs(self.geldig(Signature=handtekening), True)


class SleutelsetTests(_MetNotificatie):
    def test_sleutelset_wordt_een_keer_opgehaald_en_daarna_uit_de_cache_gelezen(self) -> None:
        for _ in range(3):
            self.assertIs(self.geldig(), True)

        self.assertEqual(self.sleutelset_opgehaald(), 1)

    def test_onbekend_sleutel_id_haalt_een_keer_opnieuw_op_en_daarna_niet_meer(self) -> None:
        self.geldig()

        for _ in range(5):
            self.assertIs(self.geldig(JWKkeyId="onbekende-sleutel"), False)

        self.assertEqual(self.sleutelset_opgehaald(), 2)

    def test_sleutelwissel_bij_ccv_wordt_opgepikt(self) -> None:
        self.geldig()
        self.ccv._signing_key = FakeCcv(_SLEUTEL)._signing_key
        nieuw = self.notificatie(self.ccv, self.client_ccv)
        with patch("payments.ccv_fake.KEY_ID", "nep-sleutel-2"):
            gewisseld = FakeNotification(
                url=nieuw.url,
                body=nieuw.body,
                headers={**nieuw.headers, "JWKkeyId": "nep-sleutel-2"},
            )

            self.assertIs(self.geldig(gewisseld), True)

    def test_sleutelset_niet_op_te_halen_is_ongeldig_en_de_volgende_probeert_opnieuw(self) -> None:
        with (
            patch.object(self.ccv, "jwk_set", side_effect=CcvTransportError("Timeout")),
            self.assertLogs("payments", "WARNING"),
        ):
            self.assertIs(self.geldig(), False)

        self.assertIs(self.geldig(), True)

    def test_andere_soort_sleutel_wordt_niet_gebruikt(self) -> None:
        echte = self.ccv.jwk_set()["keys"][0]
        for naam, jwk in (
            ("RSA", {**echte, "kty": "RSA"}),
            ("andere kromme", {**echte, "crv": "P-384"}),
            ("te korte coordinaat", {**echte, "x": "AAAA"}),
            ("kapotte coordinaat", {**echte, "y": "!!!"}),
        ):
            with self.subTest(sleutel=naam):
                cache.clear()
                with patch.object(self.ccv, "jwk_set", return_value={"keys": [jwk]}):
                    self.assertIs(self.geldig(), False)

    def test_client_leest_de_sleutelset_en_weigert_een_onleesbare(self) -> None:
        self.assertEqual(self.client_ccv.get_notification_keys()[0]["kid"], "nep-sleutel-1")

        for antwoord in (CcvResponse(200, {"keys": "geen lijst"}), CcvResponse(200, None)):
            with self.subTest(antwoord=antwoord):
                client = CcvClient(_SLEUTEL, transport=lambda *a, antwoord=antwoord, **k: antwoord)
                with self.assertRaises(CcvError):
                    client.get_notification_keys()
