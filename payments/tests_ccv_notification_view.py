"""De notificatie-ingang voor CCV, door de echte view (CCV_4f).

De pin start via de echte kassa-view met de echte stekker; de nagebootste CCV levert de
notificaties, die hier bij de ingang worden afgegeven zoals CCV dat zou doen.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any
from unittest.mock import patch

from django.core.cache import cache
from django.test import override_settings
from django.urls import resolve

from core.middleware import TenantRoutingMiddleware
from kassa.tests_pin_ccv import _TRANSPORT, CcvKassaFixture
from payments.ccv_fake import FakeCcv, FakeNotification
from payments.ccv_wire import CcvTransportError
from payments.models import Payment, TenantPaymentSettings
from payments.terminal_provider_ccv import NOTIFICATION_PATH, notification_url_for

_TIEN_SECONDEN = timedelta(seconds=10)


class _MetIngang(CcvKassaFixture):
    https = True

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)

    def lever_af(self, notificatie: FakeNotification, **afwijkend: Any) -> Any:
        koppen = {**notificatie.headers, **afwijkend.pop("koppen", {})}
        return self.client.post(
            NOTIFICATION_PATH,
            data=afwijkend.pop("body", notificatie.body),
            content_type="application/json",
            HTTP_HOST=afwijkend.pop("host", self.kassa_host),
            secure=True,
            **{f"HTTP_{naam.upper().replace('-', '_')}": waarde for naam, waarde in koppen.items()},
        )

    def notificaties(self) -> list[FakeNotification]:
        return self.ccv.pending_notifications()


class NotificatieIngangTests(_MetIngang):
    def test_route_ligt_op_het_afgesproken_pad(self) -> None:
        self.assertEqual(
            resolve(NOTIFICATION_PATH, urlconf="kassa.urls").url_name, "payments-ccv-notification"
        )

    def test_pinopdracht_vraagt_notificaties_aan_op_de_host_van_de_kassa(self) -> None:
        self.gestart("9.00")

        (melding,) = self.notificaties()

        self.assertEqual(melding.url, f"https://{self.kassa_host}{NOTIFICATION_PATH}")

    def test_zonder_https_wordt_er_geen_adres_meegegeven(self) -> None:
        self.assertEqual(notification_url_for("http://kassa.lokaal.test/api/payments/webhook/"), "")
        self.assertEqual(notification_url_for(""), "")
        self.assertEqual(
            notification_url_for("https://kassa.voorbeeld.test/api/payments/webhook/"),
            f"https://kassa.voorbeeld.test{NOTIFICATION_PATH}",
        )

    def test_statuswijziging_laat_de_betaling_landen_zonder_statuscheck(self) -> None:
        payment = self.gestart("9.00")
        self.notificaties()
        self.ccv.advance(_TIEN_SECONDEN)
        _melding, status = self.notificaties()

        resp = self.lever_af(status)

        self.assertEqual(resp.status_code, 200)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "paid")
        self.assertEqual(self.bestelling(payment).status, "completed")

    def test_terminalmelding_komt_op_de_betaling(self) -> None:
        payment = self.gestart("9.00")
        (melding,) = self.notificaties()

        resp = self.lever_af(melding)

        self.assertEqual(resp.status_code, 200)
        payment.refresh_from_db()
        self.assertEqual(payment.pos_terminal_message_number, 1)
        self.assertEqual(payment.pos_terminal_message, melding.payload["message"])

    def test_niet_bevestigd_via_een_notificatie_gaat_opzij(self) -> None:
        payment = self.gestart("11.00")
        self.notificaties()
        self.ccv.advance(_TIEN_SECONDEN)
        status = self.notificaties()[-1]

        self.lever_af(status)

        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")
        self.assertIsNotNone(payment.pos_needs_human_at)


class NotificatieZonderBewijsTests(_MetIngang):
    def klaar(self) -> tuple[Payment, FakeNotification]:
        payment = self.gestart("9.00")
        self.notificaties()
        self.ccv.advance(_TIEN_SECONDEN)
        return payment, self.notificaties()[-1]

    def assert_niets_veranderd(self, payment: Payment, resp: Any) -> None:
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content, b"OK")
        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")
        self.assertEqual(payment.pos_terminal_message_number, 0)

    def test_foute_handtekening_verandert_niets_en_wordt_gelogd(self) -> None:
        payment, status = self.klaar()
        andere = FakeCcv("iets-anders")

        with self.assertLogs("payments.views_ccv_notification", "WARNING") as log:
            resp = self.lever_af(status, koppen={"Signature": andere.sign(status.body)})

        self.assert_niets_veranderd(payment, resp)
        self.assertIn("ccv_notification_bad_signature", " ".join(log.output))

    def test_ontbrekende_handtekening_verandert_niets(self) -> None:
        payment, status = self.klaar()

        with self.assertLogs("payments.views_ccv_notification", "WARNING"):
            resp = self.client.post(
                NOTIFICATION_PATH,
                data=status.body,
                content_type="application/json",
                HTTP_HOST=self.kassa_host,
                secure=True,
            )

        self.assert_niets_veranderd(payment, resp)

    def test_gewijzigde_inhoud_met_de_oude_handtekening_verandert_niets(self) -> None:
        payment, status = self.klaar()
        vervalst = status.body.replace(b'"attempt": 1', b'"attempt": 2')

        with self.assertLogs("payments.views_ccv_notification", "WARNING"):
            resp = self.lever_af(status, body=vervalst)

        self.assert_niets_veranderd(payment, resp)

    def test_onbekende_referentie_krijgt_hetzelfde_antwoord(self) -> None:
        payment, status = self.klaar()
        inhoud = json.dumps({**status.payload, "id": "BESTAAT-NIET.1"}).encode()

        with self.assertLogs("payments.views_ccv_notification", "WARNING"):
            resp = self.lever_af(status, body=inhoud)

        self.assert_niets_veranderd(payment, resp)
        self.assertEqual(self.aanroepen("/notifications/jwk"), 0)

    def test_kapotte_of_lege_inhoud_geeft_geen_fout(self) -> None:
        payment, status = self.klaar()
        for inhoud in (b"", b"geen json", b"[1, 2]", b'"tekst"', b"\xff\xfe"):
            with (
                self.subTest(inhoud=inhoud),
                self.assertLogs("payments.views_ccv_notification", "WARNING"),
            ):
                self.assert_niets_veranderd(payment, self.lever_af(status, body=inhoud))

    def test_get_wordt_geweigerd(self) -> None:
        resp = self.client.get(NOTIFICATION_PATH, HTTP_HOST=self.kassa_host, secure=True)

        self.assertEqual(resp.status_code, 405)

    def test_bakkerij_zonder_sleutel_verwerkt_niets(self) -> None:
        payment, status = self.klaar()
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key="")

        with self.assertLogs("payments.views_ccv_notification", "WARNING"):
            resp = self.lever_af(status)

        self.assert_niets_veranderd(payment, resp)

    def test_ccv_onbereikbaar_bij_het_lezen_vraagt_om_een_herhaling(self) -> None:
        """Buiten 2xx: CCV probeert het opnieuw; er is niets veranderd."""
        payment, status = self.klaar()
        echt = self.ccv

        def alleen_sleutels(method: str, url: str, **kwargs: Any) -> Any:
            if url.endswith("/notifications/jwk"):
                return echt(method, url, **kwargs)
            raise CcvTransportError("ReadTimeout")

        with patch(_TRANSPORT, alleen_sleutels), self.assertLogs("payments", "WARNING"):
            resp = self.lever_af(status)

        self.assertEqual(resp.status_code, 503)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")

        self.assertEqual(self.lever_af(status).status_code, 200)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "paid")

    def test_notificatie_op_de_kassa_van_een_andere_bakkerij_verandert_niets(self) -> None:
        payment, status = self.klaar()
        self.other_tenant.domain = "anderebakkerij.nl"
        self.other_tenant.save(update_fields=["domain"])
        TenantRoutingMiddleware.invalidate_cache()

        with self.assertLogs("payments.views_ccv_notification", "WARNING") as log:
            resp = self.lever_af(status, host="kassa.anderebakkerij.nl")

        self.assert_niets_veranderd(payment, resp)
        self.assertIn("ccv_notification_wrong_host", " ".join(log.output))


@override_settings(RATELIMIT_ENABLE=True)
class NotificatieSnelheidsgrensTests(_MetIngang):
    """De grens telt per bakkerij: CCV levert voor alle bakkerijen af vanaf dezelfde adressen."""

    def setUp(self) -> None:
        super().setUp()
        self.other_tenant.domain = "anderebakkerij.nl"
        self.other_tenant.save(update_fields=["domain"])
        TenantRoutingMiddleware.invalidate_cache()
        self.addCleanup(TenantRoutingMiddleware.invalidate_cache)

    def klop_aan(self, host: str) -> int:
        resp = self.client.post(
            NOTIFICATION_PATH,
            data="geen json",
            content_type="application/json",
            HTTP_HOST=host,
            secure=True,
        )
        return int(resp.status_code)

    def test_drukke_bakkerij_blokkeert_de_notificaties_van_een_andere_niet(self) -> None:
        for _ in range(120):
            self.assertEqual(self.klop_aan(self.kassa_host), 200)

        self.assertEqual(self.klop_aan(self.kassa_host), 403)
        self.assertEqual(self.klop_aan("kassa.anderebakkerij.nl"), 200)
