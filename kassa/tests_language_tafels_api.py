"""Meldingen uit de API achter tafels, zaal, bewaarde mandjes en reserveringen (BO02T080)."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.models import TenantStaff
from kassa.tests_language_kastelling import HOST, TaalPaginaTests

JSON_FOUT = {
    "nl": "Ongeldige JSON.",
    "en": "Invalid JSON.",
    "de": "Ungültiges JSON.",
    "fr": "JSON invalide.",
}
GEEN_TOESTEL = {
    "nl": "Dit toestel is niet bekend als kassa.",
    "en": "This device is not known as a till.",
    "de": "Dieses Gerät ist nicht als Kasse bekannt.",
    "fr": "Cet appareil n’est pas reconnu comme caisse.",
}
MELDING = {
    "nl": "Melding niet gevonden.",
    "en": "Notification not found.",
    "de": "Meldung nicht gefunden.",
    "fr": "Notification introuvable.",
}
KLADJE = {
    "nl": "Tafel niet gevonden.",
    "en": "Table not found.",
    "de": "Tisch nicht gefunden.",
    "fr": "Table introuvable.",
}
TAFEL_PADEN = (
    "/api/tables/plan/",
    "/api/floor/save/",
    "/api/floor/size/",
    "/api/tables/open/",
    "/api/tables/add/",
    "/api/tables/settle/",
    "/api/tables/release/",
    "/api/tables/cancel/",
    "/api/tables/pin/start/",
    "/api/tables/edit-lines/",
    "/api/tables/move/",
    "/api/tables/merge/",
    "/api/tables/qr/start/",
    "/api/tables/split-pay/",
    "/api/tables/tip/",
    "/api/tables/receipt/",
    "/api/held-cart/save/",
    "/api/held-cart/discard/",
    "/api/reserveringen/gezien/",
)


@override_settings(ALLOWED_HOSTS=["*"])
class TafelsApiLanguageTests(TaalPaginaTests):
    """JSON-fouten van de tafel- en zaal-API, in de taal van de kassamedewerker."""

    def post(self, taal: str, pad: str, data: str, status: int, rol: str | None = None) -> object:
        user = User.objects.create_user(
            username=f"tafels_{taal}_{User.objects.count()}", password="kassa-wachtwoord-1"
        )  # noqa: S106
        TenantStaff.objects.create(
            user=user,
            tenant=self.tenant,
            role=rol or TenantStaff.ROLE_OWNER,
            language_preference=taal if taal != "nl" else "",
        )
        client = Client()
        client.force_login(user)
        antwoord = client.post(pad, data=data, content_type="application/json", HTTP_HOST=HOST)
        self.assertEqual(antwoord.status_code, status, (pad, antwoord.content))
        return antwoord.json()["detail"]

    def test_ongeldige_json_in_vier_talen(self) -> None:
        for taal, tekst in JSON_FOUT.items():
            for pad in TAFEL_PADEN:
                with self.subTest(taal=taal, pad=pad):
                    self.assertEqual(self.post(taal, pad, "{", 400), tekst)

    def test_toestel_onbekend_in_vier_talen(self) -> None:
        for taal, tekst in GEEN_TOESTEL.items():
            with self.subTest(taal=taal):
                self.assertEqual(
                    self.post(
                        taal,
                        "/api/tables/pin/start/",
                        '{"table_id": 1, "idempotency_key": "12345678-1234-4234-8234-123456789012"}',
                        400,
                    ),
                    tekst,
                )

    def test_melding_niet_gevonden_in_vier_talen(self) -> None:
        for taal, tekst in MELDING.items():
            with self.subTest(taal=taal):
                self.assertEqual(
                    self.post(taal, "/api/reserveringen/gezien/", '{"reservering_id": 99999}', 404),
                    tekst,
                )

    def test_bewaard_mandje_niet_gevonden_in_vier_talen(self) -> None:
        for taal, tekst in KLADJE.items():
            with self.subTest(taal=taal):
                self.assertEqual(
                    self.post(taal, "/api/held-cart/discard/", '{"held_cart_id": 99999}', 404),
                    tekst,
                )
