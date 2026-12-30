"""Meldingen uit de API achter afhalen, bestelling en geschiedenis in vier talen (BO02T062)."""

from __future__ import annotations

from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.models import TenantStaff
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE
from kassa.tests_language_kastelling import HOST, TaalPaginaTests

JSON_FOUT = {
    "nl": "Ongeldige JSON.",
    "en": "Invalid JSON.",
    "de": "Ungültiges JSON.",
    "fr": "JSON invalide.",
}
QR_FOUT = {
    "nl": "QR-betaling kon niet gestart worden. Probeer opnieuw.",
    "en": "The QR payment could not be started. Please try again.",
    "de": "Die QR-Zahlung konnte nicht gestartet werden. Versuche es erneut.",
    "fr": "Le paiement par QR code n’a pas pu être lancé. Veuillez réessayer.",
}
BITCOIN_UIT = {
    "nl": "Bitcoin staat niet aan voor deze bakkerij.",
    "en": "Bitcoin is not enabled for this bakery.",
    "de": "Bitcoin ist für diese Bäckerei nicht aktiviert.",
    "fr": "Bitcoin n’est pas activé pour cette boulangerie.",
}
BITCOIN_VOL = {
    "nl": "Bitcoin kan nu niet, de ruimte is op. Kies pin of contant.",
    "en": "Bitcoin is not possible right now, the capacity is used up. Choose card or cash.",
    "de": "Bitcoin ist gerade nicht möglich, die Kapazität ist ausgeschöpft. Wähle Karte oder Bar.",
    "fr": "Bitcoin n’est pas possible pour le moment, la capacité est épuisée. "
    "Choisissez la carte ou les espèces.",
}
BITCOIN_FOUT = {
    "nl": "Bitcoin-betaling kon niet gestart worden. Probeer opnieuw.",
    "en": "The bitcoin payment could not be started. Please try again.",
    "de": "Die Bitcoin-Zahlung konnte nicht gestartet werden. Versuche es erneut.",
    "fr": "Le paiement en bitcoin n’a pas pu être lancé. Veuillez réessayer.",
}
GEEN_TOESTEL = {
    "nl": "Geen vertrouwd toestel.",
    "en": "No trusted device.",
    "de": "Kein vertrauenswürdiges Gerät.",
    "fr": "Aucun appareil de confiance.",
}
PIN_FOUT = {
    "nl": "De pinterminal kon niet worden gestart. Probeer opnieuw.",
    "en": "The card terminal could not be started. Please try again.",
    "de": "Das Kartenterminal konnte nicht gestartet werden. Versuche es erneut.",
    "fr": "Le terminal de paiement n’a pas pu être démarré. Veuillez réessayer.",
}
AFBREKEN_FOUT = {
    "nl": "Afbreken is niet gelukt. Probeer opnieuw.",
    "en": "Cancelling did not work. Please try again.",
    "de": "Das Abbrechen hat nicht geklappt. Versuche es erneut.",
    "fr": "L’interruption n’a pas abouti. Veuillez réessayer.",
}

# Alle eindpunten van afhalen.js, bestelling.js, geschiedenis.js en hun hulpscripts die JSON lezen.
JSON_PADEN = (
    "/api/place-order/",
    "/api/retour/",
    "/api/pickup/settle/",
    "/api/pickup/upsell/",
    "/api/pickup/edit-lines/",
    "/api/pickup/refund/",
    "/api/pickup/qr/start/",
    "/api/pickup/qr/cancel/",
    "/api/pickup/pin/cancel/",
    "/api/factuur/",
)
# Het serializer-slot "bestaat de afhaal-order" laten we hier buiten beschouwing.
GELDIGE_ORDER = mock.patch(
    "kassa.serializers._validate_pickup_order_id", side_effect=lambda s, v: v
)


@override_settings(ALLOWED_HOSTS=["*"])
class AfhaalApiLanguageTests(TaalPaginaTests):
    """JSON-meldingen van de API-aanroepen van afhalen, bestelling en geschiedenis."""

    def client_voor(self, taal: str) -> Client:
        user = User.objects.create_user(
            username=f"api_{taal}_{User.objects.count()}", password="kassa-wachtwoord-1"
        )  # noqa: S106
        TenantStaff.objects.create(
            user=user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
            language_preference=taal if taal != "nl" else "",
        )
        client = Client()
        client.force_login(user)
        return client

    def detail(
        self, taal: str, pad: str, status: int, data: str = "{", toestel: bool = False
    ) -> object:
        client = self.client_voor(taal)
        if toestel:
            client.cookies[DEVICE_TOKEN_COOKIE] = "testtoken"
        antwoord = client.post(pad, data=data, content_type="application/json", HTTP_HOST=HOST)
        self.assertEqual(antwoord.status_code, status, antwoord.content)
        return antwoord.json()["detail"]

    def test_ongeldige_json_in_vier_talen(self) -> None:
        for taal, tekst in JSON_FOUT.items():
            for pad in JSON_PADEN:
                with self.subTest(taal=taal, pad=pad):
                    self.assertEqual(self.detail(taal, pad, 400), tekst)

    def test_ongeldige_json_bij_pin_en_bitcoin_in_vier_talen(self) -> None:
        for taal, tekst in JSON_FOUT.items():
            with (
                self.subTest(taal=taal),
                mock.patch("kassa.views_pin_terminal.get_active_device", return_value=object()),
                mock.patch("kassa.views_bitcoin.bitcoin_configured", return_value=True),
            ):
                self.assertEqual(
                    self.detail(taal, "/api/pickup/pin/start/", 400, toestel=True), tekst
                )
                self.assertEqual(self.detail(taal, "/api/pickup/bitcoin/start/", 400), tekst)

    def test_pin_zonder_toestel_in_vier_talen(self) -> None:
        for taal, tekst in GEEN_TOESTEL.items():
            with self.subTest(taal=taal):
                self.assertEqual(self.detail(taal, "/api/pickup/pin/start/", 400, "{}"), tekst)

    def test_bitcoin_staat_uit_in_vier_talen(self) -> None:
        for taal, tekst in BITCOIN_UIT.items():
            with self.subTest(taal=taal):
                self.assertEqual(self.detail(taal, "/api/pickup/bitcoin/start/", 400), tekst)

    def test_bitcoin_ruimte_op_en_start_mislukt_in_vier_talen(self) -> None:
        for taal in JSON_FOUT:
            with (
                self.subTest(taal=taal),
                GELDIGE_ORDER,
                mock.patch("kassa.views_bitcoin.bitcoin_configured", return_value=True),
            ):
                with mock.patch("kassa.views_bitcoin.bitcoin_inbound_room_eur", return_value=0):
                    self.assertEqual(
                        self.detail(taal, "/api/pickup/bitcoin/start/", 409, '{"order_id": 1}'),
                        BITCOIN_VOL[taal],
                    )
                with (
                    mock.patch("kassa.views_bitcoin.bitcoin_inbound_room_eur", return_value=None),
                    mock.patch(
                        "kassa.views_bitcoin.start_bitcoin_for_pickup", side_effect=RuntimeError
                    ),
                ):
                    self.assertEqual(
                        self.detail(taal, "/api/pickup/bitcoin/start/", 502, '{"order_id": 1}'),
                        BITCOIN_FOUT[taal],
                    )

    def test_qr_start_mislukt_in_vier_talen(self) -> None:
        for taal, tekst in QR_FOUT.items():
            with (
                self.subTest(taal=taal),
                GELDIGE_ORDER,
                mock.patch("kassa.views.start_qr_for_pickup", side_effect=RuntimeError),
            ):
                self.assertEqual(
                    self.detail(taal, "/api/pickup/qr/start/", 502, '{"order_id": 1}'), tekst
                )

    def test_pin_start_en_afbreken_mislukt_in_vier_talen(self) -> None:
        sleutel = '{"order_id": 1, "idempotency_key": "6f1d0c0e-3a58-4c19-9a55-0d0ff3a2f1aa"}'
        for taal in JSON_FOUT:
            with (
                self.subTest(taal=taal),
                GELDIGE_ORDER,
                mock.patch("kassa.views_pin_terminal.get_active_device", return_value=object()),
            ):
                with mock.patch(
                    "kassa.views_pin_terminal.start_pin_for_pickup", side_effect=RuntimeError
                ):
                    self.assertEqual(
                        self.detail(taal, "/api/pickup/pin/start/", 502, sleutel, toestel=True),
                        PIN_FOUT[taal],
                    )
                with mock.patch(
                    "kassa.views_pin_terminal.cancel_pin_for_pickup", side_effect=RuntimeError
                ):
                    self.assertEqual(
                        self.detail(taal, "/api/pickup/pin/cancel/", 502, '{"order_id": 1}'),
                        AFBREKEN_FOUT[taal],
                    )
