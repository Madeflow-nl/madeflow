"""Melding van de pinautomaat en de popup voor de kassier in de kassa (CCV_10b)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.test import SimpleTestCase

from kassa.tests_pin_ccv import CcvKassaFixture

_JS = Path(settings.BASE_DIR) / "static/js/kassa"
_NODE = shutil.which("node")


def _draai(script: str) -> object:
    """Laad de mixin in node en geef terug wat het script als JSON afdrukt."""
    bron = (_JS / "pin_feedback.js").read_text()
    code = f"var window = {{}};\n{bron}\nvar m = window.kassaPinFeedbackMixin();\n{script}"
    uit = subprocess.run(  # noqa: S603
        [str(_NODE), "-e", code], capture_output=True, text=True, timeout=30, check=True
    )
    return json.loads(uit.stdout)


@skipUnless(_NODE, "node ontbreekt")
class PinFeedbackGedragTests(SimpleTestCase):
    def test_melding_wordt_alleen_vervangen_door_een_hoger_volgnummer(self) -> None:
        uit = _draai(
            """
            var stappen = [];
            [["Bied de kaart aan", 2], ["Oud bericht", 1], ["Zelfde nummer", 2], ["Voer de pincode in", 3], ["", 9]]
              .forEach(function (s) {
                m.verwerkPinFeedback({terminal_message: s[0], terminal_message_number: s[1]});
                stappen.push(m.pinMelding);
              });
            m.resetPinMelding(); stappen.push(m.pinMelding);
            m.verwerkPinFeedback({terminal_message: "Nieuwe pin", terminal_message_number: 1}); stappen.push(m.pinMelding);
            console.log(JSON.stringify(stappen));
            """
        )

        self.assertEqual(
            uit,
            [
                "Bied de kaart aan",
                "Bied de kaart aan",
                "Bied de kaart aan",
                "Voer de pincode in",
                "Voer de pincode in",
                "",
                "Nieuwe pin",
            ],
        )

    def test_vraag_verschijnt_een_keer_per_betaling_en_sluit_alleen_met_de_knop(self) -> None:
        uit = _draai(
            """
            var q = {key: "41", identification: true, customer_signature: false, merchant_signature: false};
            var r = [];
            m.verwerkPinFeedback({questions: q}); r.push(!!m.pinVraag);
            m.verwerkPinFeedback({state: "paid", questions: null}); r.push(!!m.pinVraag);  // blijft staan
            m.sluitPinVraag(); r.push(!!m.pinVraag);
            m.verwerkPinFeedback({questions: q}); r.push(!!m.pinVraag);                    // niet opnieuw
            m.toonPinVraag({key: "42", identification: false, customer_signature: true}); r.push(!!m.pinVraag);
            r.push(m.pinVraagHandtekening());
            m.sluitPinVraag();
            m.toonPinVraag({key: "43", identification: false, customer_signature: false, merchant_signature: false});
            r.push(!!m.pinVraag);                                                          // niets te vragen
            m.verwerkPinFeedback(null); m.verwerkPinFeedback({});                          // Mollie: leeg
            r.push(m.pinMelding === "" && !m.pinVraag);
            console.log(JSON.stringify(r));
            """
        )

        self.assertEqual(uit, [True, True, False, False, True, True, False, True])

    def test_landde_de_uitkomst_via_een_notificatie_dan_haalt_de_kassa_de_vragen_op(self) -> None:
        uit = _draai(
            """
            var gehaald = 0;
            m._haalPinVragen = function () { gehaald += 1; };
            var r = [];
            m.verwerkPinFeedback({state: "waiting", receipts: true}); r.push(gehaald);
            m.verwerkPinFeedback({state: "paid", receipts: false, questions: null}); r.push(gehaald);
            m.verwerkPinFeedback({state: "paid", receipts: false, questions: null}); r.push(gehaald);  // eenmalig
            m.resetPinMelding();
            m.verwerkPinFeedback({state: "waiting", receipts: false});                // Mollie
            m.verwerkPinFeedback({state: "paid", receipts: false}); r.push(gehaald);
            m.resetPinMelding();
            m.verwerkPinFeedback({state: "waiting", receipts: true});
            m.verwerkPinFeedback({state: "paid", questions: {key: "7", identification: true}}); r.push(gehaald);
            console.log(JSON.stringify(r));
            """
        )

        self.assertEqual(uit, [0, 1, 1, 1, 1])


class PinFeedbackSchermTests(CcvKassaFixture):
    def html(self) -> str:
        response = self.client.get("/", HTTP_HOST=self.kassa_host)
        self.assertEqual(response.status_code, 200)
        return str(response.content.decode())

    def test_melding_staat_als_tekst_in_alle_drie_de_wachtschermen(self) -> None:
        html = self.html()

        for template in ("verkoop.html", "afhalen.html", "_tafelpaneel.html"):
            with self.subTest(template=template):
                bron = (Path(settings.BASE_DIR) / "templates/kassa" / template).read_text()
                self.assertEqual(bron.count('x-text="pinMelding"'), 1)
        self.assertNotIn('x-html="pinMelding"', html)
        self.assertIn("Op de pinautomaat", html)
        self.assertIn("Wachten op de terminal...", html)  # blijft zolang er geen melding is

    def test_popup_heeft_de_drie_varianten_en_sluit_alleen_met_de_knop(self) -> None:
        html = self.html()
        begin = html.index('<template x-if="pinVraag">')
        popup = html[begin : html.index("</template>", begin)]

        for tekst in (
            "Controleer de legitimatie",
            "Laat de klant tekenen",
            "Legitimatie en handtekening",
            "Gezien, sluiten",
            "De betaling loopt intussen door op de pinautomaat.",
        ):
            with self.subTest(tekst=tekst):
                self.assertIn(tekst, popup)
        self.assertEqual(popup.count("<button"), 1)
        self.assertIn('x-ref="pinVraagKnop"', popup)
        self.assertNotIn("@click.self", popup)
        self.assertNotIn("keydown.escape", popup)
        self.assertEqual(
            html.count('<template x-if="pinVraag">'), 2
        )  # verkoop (met tafel) en afhaal

    def test_alleen_een_echt_mislukte_pin_krijgt_de_kop_niet_betaald(self) -> None:
        """Koude blik 22 nov 2026: de kop stond ook boven "deze betaling is al voltooid"."""
        self.assertIn(
            """x-show="_lastErrorFlow === 'pin_mislukt'" x-cloak>Niet betaald""", self.html()
        )
        js = (_JS / "verkoop.js").read_text()
        self.assertEqual(js.count("'pin_mislukt'"), 1)
        mislukt = js[: js.index("'pin_mislukt'")]
        self.assertIn("data.state === 'failed'", mislukt[-400:])

    def test_alle_drie_de_flows_geven_de_statuscheck_door(self) -> None:
        for bestand in ("verkoop.js", "afhalen_pin.js", "zaal.js"):
            with self.subTest(bestand=bestand):
                js = (_JS / bestand).read_text()
                self.assertEqual(js.count("self.verwerkPinFeedback(data);"), 1)
                self.assertIn("resetPinMelding()", js)
        self.assertIn("js/kassa/pin_feedback.js", self.html())
