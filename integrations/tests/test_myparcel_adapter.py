"""MyParcelAdapter met gemockte HTTP, geen netwerk (COMMIT_22)."""

from __future__ import annotations

import base64
import json
from io import BytesIO
from typing import Any
from unittest.mock import MagicMock, patch

import requests
from django.test import SimpleTestCase
from pypdf import PdfReader

from integrations.vervoerders.base import (
    RetourAanvraag,
    Vervoerder,
    VervoerderFout,
    VervoerderTijdelijkeFout,
    ZendingAanvraag,
)
from integrations.vervoerders.myparcel import MyParcelAdapter

KEY = "GEHEIME-SLEUTEL-123"
REQ = "integrations.vervoerders.myparcel.requests.request"
SLAAP = "integrations.vervoerders.myparcel.time.sleep"


def _antwoord(
    status: int = 200,
    body: Any = None,
    content: bytes | None = None,
    retry_after: str | None = None,
) -> MagicMock:
    headers = {"Retry-After": retry_after} if retry_after else {}
    response = MagicMock(status_code=status, headers=headers)
    response.json.return_value = body if body is not None else {}
    if body is None and content is None:
        response.json.side_effect = ValueError("geen json")
    response.content = content if content is not None else json.dumps(body or {}).encode()
    return response


def _aanvraag(soort: str = "brievenbuspakje") -> ZendingAanvraag:
    return ZendingAanvraag(
        referentie="KRS-42",
        soort=soort,
        naam="Jan de Vries",
        straat="Kerkstraat",
        huisnummer="12",
        toevoeging="A",
        postcode="1234AB",
        plaats="Utrecht",
        omschrijving="Bestelling KRS-42",
    )


GEEN: dict[str, Any] = {"data": {"shipments": []}}
NIEUW: dict[str, Any] = {"data": {"ids": [{"id": 777, "reference_identifier": "KRS-42"}]}}


class MyParcelAdapterTests(SimpleTestCase):
    def setUp(self) -> None:
        self.adapter = MyParcelAdapter(KEY)

    def test_voldoet_aan_protocol(self) -> None:
        self.assertIsInstance(self.adapter, Vervoerder)

    def test_maak_zending_payload_zonder_contactgegevens(self) -> None:
        with patch(REQ, side_effect=[_antwoord(body=GEEN), _antwoord(body=NIEUW)]) as req:
            resultaat = self.adapter.maak_zending(_aanvraag())
        self.assertEqual(resultaat.extern_id, "777")
        methode, url = req.call_args.args
        kwargs = req.call_args.kwargs
        self.assertEqual((methode, url), ("POST", "https://api.myparcel.nl/shipments"))
        self.assertEqual(
            kwargs["headers"]["Content-Type"],
            "application/vnd.shipment+json;charset=utf-8;version=1.1",
        )
        self.assertEqual(
            kwargs["headers"]["Authorization"], "bearer " + base64.b64encode(KEY.encode()).decode()
        )
        zending = kwargs["json"]["data"]["shipments"][0]
        self.assertEqual(zending["reference_identifier"], "KRS-42")
        self.assertEqual(zending["options"]["package_type"], 2)
        ontvanger = zending["recipient"]
        self.assertEqual(
            (ontvanger["street"], ontvanger["number"], ontvanger["number_suffix"]),
            ("Kerkstraat", "12", "A"),
        )
        self.assertNotIn("email", ontvanger)
        self.assertNotIn("phone", ontvanger)
        self.assertEqual(kwargs["timeout"], (5, 20))

    def test_pakket_is_package_type_1(self) -> None:
        with patch(REQ, side_effect=[_antwoord(body=GEEN), _antwoord(body=NIEUW)]) as req:
            self.adapter.maak_zending(_aanvraag("pakket"))
        self.assertEqual(
            req.call_args.kwargs["json"]["data"]["shipments"][0]["options"]["package_type"], 1
        )

    def test_idempotent_op_referentie(self) -> None:
        bestaand = {"data": {"shipments": [{"id": 555, "reference_identifier": "KRS-42"}]}}
        with patch(REQ, return_value=_antwoord(body=bestaand)) as req:
            resultaat = self.adapter.maak_zending(_aanvraag())
        self.assertEqual(resultaat.extern_id, "555")
        self.assertEqual(req.call_count, 1)
        self.assertEqual(req.call_args.kwargs["params"], {"reference_identifier": "KRS-42"})

    def test_haal_label_pdf(self) -> None:
        with patch(REQ, return_value=_antwoord(content=b"%PDF-1.4 x")) as req:
            self.assertTrue(self.adapter.haal_label("777").startswith(b"%PDF"))
        self.assertEqual(req.call_args.args[1], "https://api.myparcel.nl/shipment_labels/777")
        self.assertEqual(req.call_args.kwargs["headers"]["Accept"], "application/pdf")
        self.assertEqual(req.call_args.kwargs["params"], {"format": "A6"})
        with patch(REQ, return_value=_antwoord(body={"data": {"pdfs": {"url": "x"}}})):
            with self.assertRaises(VervoerderTijdelijkeFout):
                self.adapter.haal_label("777")

    def test_label_geweigerd_zonder_uitleg_noemt_betalen(self) -> None:
        """Een label-weigering zonder leesbare reden wijst op een onbetaalde zending."""
        with patch(REQ, return_value=_antwoord(400, content=b"")):
            with self.assertRaisesMessage(VervoerderFout, "Nog niet betaald") as ctx:
                self.adapter.haal_label("777")
        self.assertNotIsInstance(ctx.exception, VervoerderTijdelijkeFout)

    def test_maak_retour(self) -> None:
        with patch(REQ, return_value=_antwoord(body=NIEUW)) as req:
            self.adapter.maak_retour(
                RetourAanvraag(parent_extern_id="777", naam="Jan", email="jan@x.nl")
            )
        kwargs = req.call_args.kwargs
        self.assertEqual(
            kwargs["headers"]["Content-Type"], "application/vnd.return_shipment+json;charset=utf-8"
        )
        self.assertEqual(kwargs["json"]["data"]["return_shipments"][0]["parent"], 777)

    def test_vertaal_status(self) -> None:
        vertaling = self.adapter.vertaal_status(
            {"shipment_id": 1, "status": 3, "barcode": "3SABC"}, "1234 AB"
        )
        assert vertaling is not None
        self.assertEqual((vertaling.status, vertaling.barcode), ("onderweg", "3SABC"))
        self.assertEqual(
            vertaling.track_url, "https://postnl.nl/tracktrace/?B=3SABC&P=1234AB&D=NL&T=C"
        )
        self.assertIsNone(self.adapter.vertaal_status({"status": 13}, "1234AB"))
        self.assertIsNone(self.adapter.vertaal_status({"status": "success"}, "1234AB"))

    def test_controleer_verbinding(self) -> None:
        with patch(REQ, return_value=_antwoord(body=GEEN)):
            self.adapter.controleer_verbinding()
        for code in (401, 403):
            with self.subTest(code=code), patch(REQ, return_value=_antwoord(status=code)):
                with self.assertRaisesMessage(VervoerderFout, "De API-key klopt niet"):
                    self.adapter.controleer_verbinding()

    def test_429_een_retry_dan_tijdelijk(self) -> None:
        with (
            patch(SLAAP) as slaap,
            patch(REQ, side_effect=[_antwoord(429, retry_after="60"), _antwoord(body=GEEN)]),
        ):
            self.adapter.controleer_verbinding()
        slaap.assert_called_once_with(5.0)
        with patch(SLAAP), patch(REQ, return_value=_antwoord(429)) as req:
            with self.assertRaises(VervoerderTijdelijkeFout):
                self.adapter.controleer_verbinding()
        self.assertEqual(req.call_count, 2)

    def test_5xx_en_timeout_tijdelijk_4xx_blijvend(self) -> None:
        with patch(REQ, return_value=_antwoord(502)), self.assertRaises(VervoerderTijdelijkeFout):
            self.adapter.controleer_verbinding()
        with (
            patch(REQ, side_effect=requests.Timeout("traag")),
            self.assertRaises(VervoerderTijdelijkeFout),
        ):
            self.adapter.controleer_verbinding()
        fout = {"errors": [{"code": 3505, "message": "Postcode is ongeldig"}]}
        with patch(REQ, side_effect=[_antwoord(body=GEEN), _antwoord(422, body=fout)]):
            with self.assertRaisesMessage(VervoerderFout, "Postcode is ongeldig") as ctx:
                self.adapter.maak_zending(_aanvraag())
        self.assertNotIsInstance(ctx.exception, VervoerderTijdelijkeFout)

    def test_key_lekt_nergens(self) -> None:
        geheim = base64.b64encode(KEY.encode()).decode()
        for gevolg in (
            _antwoord(401),
            _antwoord(500),
            requests.ConnectionError(f"Authorization {geheim}"),
        ):
            with (
                self.subTest(gevolg=gevolg),
                self.assertLogs("integrations", level="WARNING") as logs,
            ):
                with patch(REQ, side_effect=[gevolg]), self.assertRaises(VervoerderFout) as ctx:
                    self.adapter.controleer_verbinding()
            tekst = str(ctx.exception) + repr(ctx.exception.__cause__) + "".join(logs.output)
            self.assertNotIn(KEY, tekst)
            self.assertNotIn(geheim, tekst)

    def test_registreer_webhook_idempotent(self) -> None:
        url = "https://madeflow.nl/webhooks/vervoerder/x/y/"
        bestaand = {
            "data": {
                "webhook_subscriptions": [{"id": 3, "hook": "shipment_status_change", "url": url}]
            }
        }
        with patch(REQ, return_value=_antwoord(body=bestaand)) as req:
            self.adapter.registreer_webhook(url)
        self.assertEqual(req.call_count, 1)
        with patch(
            REQ,
            side_effect=[
                _antwoord(body={"data": {"webhook_subscriptions": []}}),
                _antwoord(body={}),
            ],
        ) as req:
            self.adapter.registreer_webhook(url)
        self.assertEqual(
            req.call_args.kwargs["json"]["data"]["webhook_subscriptions"][0],
            {"hook": "shipment_status_change", "url": url},
        )


class MyParcelRetourIdempotentTests(SimpleTestCase):
    def test_bestaande_retour_op_referentie_geen_tweede_post(self) -> None:
        bestaand = {"data": {"shipments": [{"id": 901, "reference_identifier": "T-9-R1"}]}}
        with patch(REQ, return_value=_antwoord(body=bestaand)) as req:
            resultaat = MyParcelAdapter(KEY).maak_retour(
                RetourAanvraag(
                    parent_extern_id="777", naam="Jan", email="jan@x.nl", referentie="T-9-R1"
                )
            )
        self.assertEqual(resultaat.extern_id, "901")
        self.assertEqual(req.call_count, 1)

    def test_nieuwe_retour_stuurt_referentie_mee(self) -> None:
        with patch(REQ, side_effect=[_antwoord(body=GEEN), _antwoord(body=NIEUW)]) as req:
            MyParcelAdapter(KEY).maak_retour(
                RetourAanvraag(
                    parent_extern_id="777", naam="Jan", email="jan@x.nl", referentie="T-9-R1"
                )
            )
        retour = req.call_args.kwargs["json"]["data"]["return_shipments"][0]
        self.assertEqual(retour["reference_identifier"], "T-9-R1")


def _pdf(paginas: int) -> bytes:
    from integrations.vervoerders.nep import NepAdapter

    return NepAdapter().haal_label("777", colli=paginas)


class MyParcelMultiColloTests(SimpleTestCase):
    """Meer pakketten naar één adres: secondary_shipments (API-docs 7, 6.F.1), alle labels."""

    def setUp(self) -> None:
        self.adapter = MyParcelAdapter(KEY)

    def _aanvraag(self, colli: int, soort: str = "pakket", land: str = "NL") -> ZendingAanvraag:
        from dataclasses import replace

        return replace(_aanvraag(soort), colli=colli, land=land)

    def test_drie_pakketten_twee_lege_secondary_shipments(self) -> None:
        with patch(REQ, side_effect=[_antwoord(body=GEEN), _antwoord(body=NIEUW)]) as req:
            self.assertEqual(self.adapter.maak_zending(self._aanvraag(3)).extern_id, "777")
        zending = req.call_args.kwargs["json"]["data"]["shipments"][0]
        self.assertEqual(zending["secondary_shipments"], [{}, {}])
        self.assertEqual(zending["options"]["package_type"], 1)
        self.assertEqual(zending["carrier"], 1)  # PostNL

    def test_een_pakket_geen_secondary_shipments(self) -> None:
        with patch(REQ, side_effect=[_antwoord(body=GEEN), _antwoord(body=NIEUW)]) as req:
            self.adapter.maak_zending(self._aanvraag(1))
        self.assertNotIn(
            "secondary_shipments", req.call_args.kwargs["json"]["data"]["shipments"][0]
        )

    def test_multi_collo_alleen_pakket_in_nederland(self) -> None:
        for soort, land in (("brievenbuspakje", "NL"), ("pakket", "DE")):
            with self.subTest(soort=soort, land=land):
                with patch(REQ, return_value=_antwoord(body=GEEN)) as req:
                    with self.assertRaisesMessage(VervoerderFout, "Nederland of België"):
                        self.adapter.maak_zending(self._aanvraag(2, soort, land))
                self.assertEqual(req.call_count, 1)  # alleen de idempotentie-zoekvraag

    def test_belgie_mag_multi_collo(self) -> None:
        with patch(REQ, side_effect=[_antwoord(body=GEEN), _antwoord(body=NIEUW)]) as req:
            self.adapter.maak_zending(self._aanvraag(2, land="BE"))
        zending = req.call_args.kwargs["json"]["data"]["shipments"][0]
        self.assertEqual(zending["secondary_shipments"], [{}])

    def test_idempotent_adopteert_de_hoofdzending(self) -> None:
        bestaand = {
            "data": {
                "shipments": [
                    {"id": 778, "multi_collo_main_shipment_id": 777},
                    {"id": 777, "multi_collo_main_shipment_id": None},
                ]
            }
        }
        with patch(REQ, return_value=_antwoord(body=bestaand)):
            self.assertEqual(self.adapter.maak_zending(self._aanvraag(2)).extern_id, "777")

    def test_label_hoofdzending_met_alle_paginas_een_call(self) -> None:
        with patch(REQ, return_value=_antwoord(content=_pdf(3))) as req:
            pdf = self.adapter.haal_label("777", colli=3)
        self.assertEqual(len(PdfReader(BytesIO(pdf)).pages), 3)
        self.assertEqual(req.call_count, 1)

    def test_label_aanvullen_met_alle_ids(self) -> None:
        zending = {
            "data": {"shipments": [{"id": 777, "secondary_shipments": [{"id": 778}, {"id": 779}]}]}
        }
        with patch(
            REQ,
            side_effect=[
                _antwoord(content=_pdf(1)),
                _antwoord(body=zending),
                _antwoord(content=_pdf(3)),
            ],
        ) as req:
            pdf = self.adapter.haal_label("777", colli=3)
        self.assertEqual(len(PdfReader(BytesIO(pdf)).pages), 3)
        self.assertEqual(
            req.call_args.args[1], "https://api.myparcel.nl/shipment_labels/777;778;779"
        )

    def test_te_weinig_labels_tijdelijke_fout(self) -> None:
        zending = {"data": {"shipments": [{"id": 777, "secondary_shipments": [{"id": 778}]}]}}
        with patch(REQ, side_effect=[_antwoord(content=_pdf(1)), _antwoord(body=zending)]):
            with self.assertRaises(VervoerderTijdelijkeFout):
                self.adapter.haal_label("777", colli=3)
        volledig = {
            "data": {"shipments": [{"id": 777, "secondary_shipments": [{"id": 778}, {"id": 779}]}]}
        }
        with patch(
            REQ,
            side_effect=[
                _antwoord(content=_pdf(1)),
                _antwoord(body=volledig),
                _antwoord(content=_pdf(2)),
            ],
        ):
            with self.assertRaises(VervoerderTijdelijkeFout):
                self.adapter.haal_label("777", colli=3)
