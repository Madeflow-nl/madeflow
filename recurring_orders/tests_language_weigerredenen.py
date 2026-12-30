"""Weigerredenen van vaste bestellingen in vier talen.

Backoffice (BO04T131 en verder) en de taal van het verzoek (COMMIT_61T029): de NL-bron staat
als gettext_noop in de service; elke raise- of returnplek vertaalt in de actieve taal. NL
woordelijk gelijk.
"""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone, translation

from accounts.models import CustomerAccount
from api.tests._base import OrderCreateEndpointTestBase
from orders.models import PickupLocation
from orders.services.webshop_checkout import CheckoutValidationError, _toets_nulpad_na_rekenen
from orders.tests_language_hulp import BestellingTaalTestCase
from recurring_orders.services import vaste_bestelling_wijzig
from recurring_orders.services.self_start import fulfilment_refusal_reason

TOONBANK = {
    "nl": "Een verkoop aan de toonbank kan niet automatisch terugkomen.",
    "en": "A sale at the counter cannot repeat automatically.",
    "de": "Ein Verkauf an der Theke kann nicht automatisch wiederkommen.",
    "fr": "Une vente au comptoir ne peut pas revenir automatiquement.",
}
DUBBEL = {
    "nl": "Stop de bestaande herhaling eerst via 'Mijn herhalingen'.",
    "en": "Stop the existing one first via 'My recurring orders'.",
    "de": "Beende die bestehende zuerst über „Meine wiederkehrenden Bestellungen“.",
    "fr": "Arrêtez d’abord la commande existante via « Mes commandes récurrentes ».",
}


POORT_DICHT = {
    "nl": "Automatische incasso staat uit voor deze bakkerij.",
    "en": "Direct debit is switched off for this bakery.",
    "de": "Die Lastschrift ist für diese Bäckerei ausgeschaltet.",
    "fr": "Le prélèvement automatique est désactivé pour cette boulangerie.",
}
DUBBELE_MACHTIGING = {
    "nl": "Er bestaat al een herhaling voor deze bestelling. Stop de bestaande herhaling eerst",
    "en": "A recurring order already exists for this order. Stop the existing one first",
    "de": "Für diese Bestellung gibt es bereits eine wiederkehrende Bestellung. Beende die",
    "fr": "Il existe déjà une commande récurrente pour cette commande. Arrêtez d’abord",
}
MOLLIE = "payments.services_direct_debit.MollieClient"


@override_settings(ALLOWED_HOSTS=["*"])
class WeigerredenBackofficeTests(BestellingTaalTestCase):
    def test_toolbar_toont_de_reden_voor_een_toonbankverkoop_in_de_taal(self) -> None:
        order = self.maak_bestelling(fulfilment_type="counter", pickup_location=None)
        for taal, zin in TOONBANK.items():
            html = self.pagina(taal, reverse("orders:detail", args=[order.id]))
            self.assertIn(zin, html, taal)
            if taal != "nl":
                self.assertNotIn("kan niet automatisch terugkomen", html, taal)

    def test_api_geeft_dubbele_herhaling_in_de_taal_van_de_medewerker(self) -> None:
        locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", address="Straat 1"
        )
        order = self.maak_bestelling(pickup_location=locatie)
        body = json.dumps(
            {
                "customer": order.customer_id,
                "template_order": order.id,
                "frequency": "weekly",
                "weekday_mask": [],
                "interval_days": None,
                "start_date": (timezone.localdate() + timedelta(days=1)).isoformat(),
            }
        )
        eerste = self.client_voor("nl").post(
            "/api/order-schedules/", data=body, content_type="application/json"
        )
        self.assertEqual(eerste.status_code, 201, eerste.content)
        for taal, zin in DUBBEL.items():
            tweede = self.client_voor(taal).post(
                "/api/order-schedules/", data=body, content_type="application/json"
            )
            self.assertEqual(tweede.status_code, 400, tweede.content)
            self.assertIn(zin, json.dumps(tweede.json(), ensure_ascii=False), taal)


@override_settings(ALLOWED_HOSTS=["*"])
class WeigerredenIncassoTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = "test_aBcD1234567890aBcD1234567890xy"
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        self.locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", address="Straat 1"
        )
        self.order = self.maak_bestelling(pickup_location=self.locatie)

    def _body(self) -> str:
        return json.dumps(
            {
                "customer": self.order.customer_id,
                "template_order": self.order.id,
                "frequency": "weekly",
                "weekday_mask": [],
                "interval_days": None,
                "start_date": (timezone.localdate() + timedelta(days=1)).isoformat(),
                "payment_method": "direct_debit",
            }
        )

    def _post(self, taal: str) -> Any:
        return self.client_voor(taal).post(
            "/api/order-schedules/", data=self._body(), content_type="application/json"
        )

    def test_poort_dicht_in_de_taal_van_de_medewerker(self) -> None:
        self.tenant.direct_debit_enabled = False
        self.tenant.save(update_fields=["direct_debit_enabled"])
        for taal, zin in POORT_DICHT.items():
            response = self._post(taal)
            self.assertEqual(response.status_code, 400, response.content)
            self.assertIn(zin, json.dumps(response.json(), ensure_ascii=False), taal)

    def test_poort_dicht_staat_ook_in_de_betaalwijzekeuze_van_de_orderdetail(self) -> None:
        self.tenant.direct_debit_enabled = False
        self.tenant.save(update_fields=["direct_debit_enabled"])
        for taal in ("nl", "en"):
            html = self.pagina(taal, reverse("orders:detail", args=[self.order.id]))
            self.assertIn(f"({POORT_DICHT[taal]})", html, taal)

    def test_tweede_aanvraag_geeft_de_dubbele_herhaling_in_de_taal(self) -> None:
        with patch(MOLLIE) as mock_client:
            client = MagicMock()
            client.methods.list.return_value = [MagicMock(id="ideal"), MagicMock(id="directdebit")]
            mock_client.return_value = client
            self.assertEqual(self._post("nl").status_code, 201)
            for taal, zin in DUBBELE_MACHTIGING.items():
                response = self._post(taal)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn(zin, json.dumps(response.json(), ensure_ascii=False), taal)


NIET_GRATIS = {
    "nl": "Deze bestelling kost iets, dus je vaste bestelling loopt via automatische incasso.",
    "en": "This order costs something, so your recurring order runs by direct debit.",
    "de": "Diese Bestellung kostet etwas, daher läuft deine wiederkehrende Bestellung per",
    "fr": "Cette commande a un coût, votre commande récurrente passe donc par prélèvement",
}
NIETS_TE_BETALEN = {
    "nl": "Bij 100% korting valt er niets te betalen.",
    "en": "With a 100% discount there is nothing to pay.",
    "de": "Bei 100% Rabatt gibt es nichts zu bezahlen.",
    "fr": "Avec une réduction de 100%, il n’y a rien à payer.",
}
KOST_IETS = {
    "nl": "Met deze wijziging kost je vaste bestelling iets",
    "en": "With this change your recurring order would cost something",
    "de": "Mit dieser Änderung würde deine wiederkehrende Bestellung etwas kosten",
    "fr": "Avec cette modification, votre commande récurrente aurait un coût",
}


class WeigerredenenTalenTests(OrderCreateEndpointTestBase):
    def setUp(self) -> None:
        super().setUp()
        # Klant zonder rekening met 100% korting, zoals NulklantCheckoutTests.
        self.account = CustomerAccount.objects.create(
            user=User.objects.create(username="nul-taal"),
            customer=self.existing_customer,
            tenant=self.tenant,
            allows_on_account=False,
            discount_percentage=Decimal("100.00"),
            discount_includes_options=True,
        )
        self.existing_customer.price_category = self.retail
        self.existing_customer.save(update_fields=["price_category"])

    def test_checkout_weigert_in_de_taal_van_het_verzoek(self) -> None:
        order = MagicMock(fulfilment_type="pickup", customer=self.existing_customer)
        for taal in NIET_GRATIS:
            with self.subTest(taal=taal), translation.override(taal):
                with patch(
                    "recurring_orders.services.mandate_overview.build_order_overview",
                    return_value=MagicMock(total=Decimal("0.55")),
                ):
                    with self.assertRaisesMessage(CheckoutValidationError, NIET_GRATIS[taal]):
                        _toets_nulpad_na_rekenen(order, {"payment_method": ""}, self.account)
                with patch(
                    "recurring_orders.services.mandate_overview.build_order_overview",
                    return_value=MagicMock(total=Decimal("0.00")),
                ):
                    with self.assertRaisesMessage(CheckoutValidationError, NIETS_TE_BETALEN[taal]):
                        _toets_nulpad_na_rekenen(
                            order, {"payment_method": "direct_debit"}, self.account
                        )

    def test_toonbank_en_wijziging_die_iets_kost(self) -> None:
        for taal in TOONBANK:
            with self.subTest(taal=taal), translation.override(taal):
                reden = fulfilment_refusal_reason(self.tenant, None, fulfilment_type="counter")
                self.assertEqual(reden, TOONBANK[taal])
                with patch.object(
                    vaste_bestelling_wijzig, "_bedrag_per_keer", return_value=Decimal("1")
                ):
                    with self.assertRaisesMessage(Exception, KOST_IETS[taal]):
                        vaste_bestelling_wijzig._toets_nog_nul(MagicMock(), True)
