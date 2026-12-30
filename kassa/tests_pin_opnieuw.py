"""'Opnieuw' na een pinstart waarvan de uitkomst onbekend is (koude blik blok B, bevinding 3).

Kwam het antwoord op het starten niet aan, dan kan de betaling bij de aanbieder bestaan.
Een verse sleutel maakt dan een tweede bestelling en de eerste betaling is nergens meer
aan te koppelen: de klant kan dubbel betalen. Dezelfde sleutel is dezelfde poging.
"""

from __future__ import annotations

from pathlib import Path
from unittest import skipUnless
from uuid import uuid4

from django.conf import settings
from django.test import SimpleTestCase

from kassa.tests_pin_ccv import AntwoordKwijt, CcvKassaFixture
from kassa.tests_pin_feedback_scherm import _NODE, _draai
from orders.models import Order
from payments.models import Payment, TenantPaymentSettings

_JS = Path(settings.BASE_DIR) / "static/js/kassa"

_OPZET = """
var n = 0;
m._genUuid = function () { n += 1; return 'vers-' + n; };
m._idempotencyKey = 'eerste';
"""


class StartZegtOfDePogingNogLeeftTests(CcvKassaFixture):
    def test_antwoord_kwijt_meldt_dezelfde_poging_en_opnieuw_maakt_geen_tweede_bestelling(
        self,
    ) -> None:
        self.hang_in(AntwoordKwijt(self.ccv))
        sleutel = str(uuid4())

        with self.assertLogs("payments", "WARNING"):
            eerste = self.start("20.00", sleutel)

        self.assertEqual(eerste.status_code, 400, eerste.content)
        self.assertIs(eerste.json()["same_attempt"], True)

        tweede = self.start("20.00", sleutel)

        self.assertEqual(tweede.status_code, 200, tweede.content)
        self.assertEqual(Order.objects.filter(tenant=self.tenant).count(), 1)
        self.assertEqual(Payment.objects.filter(method="pointofsale").count(), 1)
        self.assertEqual(self.aanroepen("/payment"), 2)
        payment = Payment.objects.get(method="pointofsale")
        self.assertEqual(payment.pos_reference, self.ccv.reference_for(sleutel))

    def test_definitieve_afwijzing_meldt_geen_levende_poging(self) -> None:
        """Bezette terminal: de poging is dood, 'Opnieuw' hoort een verse sleutel te nemen."""
        with self.assertLogs("payments", "WARNING"):
            resp = self.start("4.00")

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIs(resp.json()["same_attempt"], False)

    def test_start_zonder_betaling_meldt_geen_levende_poging(self) -> None:
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key="")

        with self.assertLogs("kassa", "ERROR"):
            resp = self.start("20.00")

        self.assertEqual(resp.status_code, 502)
        self.assertIs(resp.json()["same_attempt"], False)

    def test_sleutel_van_een_andere_bakkerij_telt_niet(self) -> None:
        from payments.services_terminal_intent import pos_attempt_unresolved

        self.hang_in(AntwoordKwijt(self.ccv))
        sleutel = str(uuid4())
        with self.assertLogs("payments", "WARNING"):
            self.start("20.00", sleutel)

        self.assertTrue(pos_attempt_unresolved(self.tenant, sleutel))
        self.assertFalse(pos_attempt_unresolved(self.other_tenant, sleutel))


@skipUnless(_NODE, "node ontbreekt")
class OpnieuwKiestDeSleutelTests(SimpleTestCase):
    def sleutels(self, stappen: str) -> object:
        return _draai(_OPZET + stappen + "console.log(JSON.stringify(uit));")

    def test_geen_antwoord_of_levende_poging_houdt_de_sleutel(self) -> None:
        uit = self.sleutels(
            """
            var uit = [];
            m.merkPinStartFout(null); uit.push(m.pinSleutelVoorOpnieuw());
            m.merkPinStartFout({detail: 'x', same_attempt: true}); uit.push(m.pinSleutelVoorOpnieuw());
            """
        )

        self.assertEqual(uit, ["eerste", "eerste"])

    def test_afwijzing_of_gewoon_mislukte_pin_krijgt_een_verse_sleutel(self) -> None:
        uit = self.sleutels(
            """
            var uit = [];
            m.merkPinStartFout({detail: 'bezet', same_attempt: false}); uit.push(m.pinSleutelVoorOpnieuw());
            m.merkPinStartFout({detail: 'oude server'}); uit.push(m.pinSleutelVoorOpnieuw());
            uit.push(m.pinSleutelVoorOpnieuw());
            """
        )

        self.assertEqual(uit, ["vers-1", "vers-2", "vers-3"])

    def test_het_onthouden_geldt_een_keer_en_vervalt_bij_een_gestarte_pin(self) -> None:
        uit = self.sleutels(
            """
            var uit = [];
            m.merkPinStartFout(null); m.pinSleutelVoorOpnieuw(); uit.push(m.pinSleutelVoorOpnieuw());
            m.merkPinStartFout(null); m.resetPinMelding(); uit.push(m.pinSleutelVoorOpnieuw());
            m.merkPinStartFout(null); uit.push(m._lastErrorFlow);
            m._idempotencyKey = null; uit.push(m.pinSleutelVoorOpnieuw());
            """
        )

        self.assertEqual(uit, ["vers-1", "vers-2", "pin", "vers-3"])

    def test_de_toonbank_gebruikt_het_bij_starten_en_bij_opnieuw(self) -> None:
        js = (_JS / "verkoop.js").read_text()
        start = js[js.index("fetch('/api/pin/start/'") : js.index("_startPinPoll: function")]

        self.assertIn("self.merkPinStartFout(res.data);", start)
        self.assertIn("self.merkPinStartFout(null);", start)
        opnieuw = js[js.index("retryAfterError: function") : js.index("finalizeSale: function")]
        self.assertIn("this._idempotencyKey = this.pinSleutelVoorOpnieuw();", opnieuw)
        self.assertNotIn("_genUuid", opnieuw)
