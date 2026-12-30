"""Meldingen uit de API achter het verkoopscherm in vier talen (BO02T044)."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, override_settings

from bakery_backoffice.views import KASSA_CSRF_MESSAGE
from core.models import TenantStaff
from kassa.tests_language_kastelling import HOST, TaalPaginaTests

# (methode, pad, status, JSON-sleutel) -> tekst per taal
JSON_FOUT = {
    "nl": "Ongeldige JSON.",
    "en": "Invalid JSON.",
    "de": "Ungültiges JSON.",
    "fr": "JSON invalide.",
}
ONBEKEND = {
    "nl": "Onbekende order.",
    "en": "Unknown order.",
    "de": "Unbekannte Bestellung.",
    "fr": "Commande inconnue.",
}
BITCOIN_UIT = {
    "nl": "Bitcoin staat niet aan voor deze bakkerij.",
    "en": "Bitcoin is not enabled for this bakery.",
    "de": "Bitcoin ist für diese Bäckerei nicht aktiviert.",
    "fr": "Bitcoin n’est pas activé pour cette boulangerie.",
}
GEEN_TOESTEL = {
    "nl": "Geen vertrouwd toestel.",
    "en": "No trusted device.",
    "de": "Kein vertrauenswürdiges Gerät.",
    "fr": "Aucun appareil de confiance.",
}
SESSIE = {
    "nl": "Je sessie is verlopen. Herlaad de kassa en probeer het opnieuw.",
    "en": "Your session has expired. Reload the till and try again.",
    "de": "Deine Sitzung ist abgelaufen. Lade die Kasse neu und versuche es erneut.",
    "fr": "Votre session a expiré. Rechargez la caisse et réessayez.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class VerkoopApiLanguageTests(TaalPaginaTests):
    """JSON-fouten van de API-aanroepen van verkoop.js, in de taal van de kassamedewerker."""

    def client_voor(self, taal: str, csrf: bool = False) -> Client:
        user = User.objects.create_user(
            username=f"api_{taal}_{User.objects.count()}", password="kassa-wachtwoord-1"
        )  # noqa: S106
        TenantStaff.objects.create(
            user=user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
            language_preference=taal if taal != "nl" else "",
        )
        client = Client(enforce_csrf_checks=csrf)
        client.force_login(user)
        return client

    def detail(self, taal: str, methode: str, pad: str, status: int, **kwargs: object) -> object:
        client = self.client_voor(taal)
        antwoord = getattr(client, methode)(pad, HTTP_HOST=HOST, **kwargs)
        self.assertEqual(antwoord.status_code, status, antwoord.content)
        return antwoord.json()["detail"]

    def test_ongeldige_json_in_vier_talen(self) -> None:
        for taal, tekst in JSON_FOUT.items():
            for pad in ("/api/checkout/", "/api/qr/start/", "/api/qr/cancel/"):
                with self.subTest(taal=taal, pad=pad):
                    self.assertEqual(
                        self.detail(
                            taal, "post", pad, 400, data="{", content_type="application/json"
                        ),
                        tekst,
                    )

    def test_onbekende_order_in_vier_talen(self) -> None:
        for taal, tekst in ONBEKEND.items():
            for pad in ("/api/qr/status/?order_id=99999", "/api/pin/status/?order_id=99999"):
                with self.subTest(taal=taal, pad=pad):
                    self.assertEqual(self.detail(taal, "get", pad, 404), tekst)

    def test_qr_status_geeft_de_echte_betaalwijze_in_vier_talen(self) -> None:
        from decimal import Decimal

        from django.utils import timezone

        from orders.models import Order, OrderCreatedVia
        from payments.models import Payment

        def order(methode: str) -> Order:
            nieuw = Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                status="completed",
                created_via=OrderCreatedVia.KASSA,
                order_date=timezone.now(),
                total=Decimal("5.00"),
                payment_method="mollie",
            )
            Payment.objects.create(
                order=nieuw,
                method=methode,
                amount=nieuw.total,
                status="paid",
                paid_at=timezone.now(),
            )
            return nieuw

        verwacht = {
            "ideal": {t: "iDEAL" for t in ("nl", "en", "de", "fr")},
            "creditcard": {
                "nl": "Creditcard",
                "en": "Credit card",
                "de": "Kreditkarte",
                "fr": "Carte de crédit",
            },
            "": {
                "nl": "Online betaling",
                "en": "Online payment",
                "de": "Online-Zahlung",
                "fr": "Paiement en ligne",
            },
        }
        for methode, per_taal in verwacht.items():
            bestelling = order(methode)
            for taal, tekst in per_taal.items():
                with self.subTest(methode=methode, taal=taal):
                    antwoord = self.client_voor(taal).get(
                        f"/api/qr/status/?order_id={bestelling.pk}", HTTP_HOST=HOST
                    )
                    self.assertEqual(antwoord.status_code, 200)
                    self.assertEqual(antwoord.json()["method_label"], tekst)

    def test_bitcoin_staat_uit_in_vier_talen(self) -> None:
        for taal, tekst in BITCOIN_UIT.items():
            with self.subTest(taal=taal):
                self.assertEqual(
                    self.detail(
                        taal,
                        "post",
                        "/api/bitcoin/start/",
                        400,
                        data="{",
                        content_type="application/json",
                    ),
                    tekst,
                )

    def test_geen_vertrouwd_toestel_in_vier_talen(self) -> None:
        for taal, tekst in GEEN_TOESTEL.items():
            for pad in ("/api/pin/terminal/set/", "/api/pin/start/"):
                with self.subTest(taal=taal, pad=pad):
                    self.assertEqual(
                        self.detail(
                            taal, "post", pad, 400, data="{}", content_type="application/json"
                        ),
                        tekst,
                    )

    def test_verlopen_sessie_bij_csrf_in_vier_talen(self) -> None:
        for taal, tekst in SESSIE.items():
            client = self.client_voor(taal, csrf=True)
            antwoord = client.post(
                "/api/checkout/", data="{}", content_type="application/json", HTTP_HOST=HOST
            )
            with self.subTest(taal=taal):
                self.assertEqual(antwoord.status_code, 403)
                self.assertEqual(antwoord.json()["detail"], tekst)
        # De constante blijft de Nederlandse bron.
        self.assertEqual(str(KASSA_CSRF_MESSAGE), SESSIE["nl"])
