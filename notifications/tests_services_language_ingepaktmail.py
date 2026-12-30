"""Ingepakt-mail bij post: vaste teksten, preheader en dagkoppen in de mailtaal (76T017)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications.email_queue._renderers_verzenden import render_order_ingepakt
from notifications.email_queue.render_language import presentatietaal
from notifications.services.verzendmail_tekst import dagkoppen, mail_waarden
from orders.models import Order, OrderLine
from products.models import Product

DINSDAG = date(2026, 10, 6)
VERWACHT = {
    "nl": "Bestelling PP-17 is ingepakt|Ingepakt en klaar voor de reis|Dit zit erin|Verzonden <br> "
    '<strong style="font-size: 15px; color: #3b3320">Donderdag 8 oktober</strong>|Verwacht bij je|'
    "Vrijdag 9 oktober|Het is een brievenbuspakje, je hoeft er niet voor thuis te blijven.",
    "en": "Order PP-17 has been packed|Packed and ready to go|What’s inside|Shipping|Thursday 8 "
    "October|Expected delivery|Friday 9 October|It is a letterbox parcel, so you do not need to "
    "stay home for it.",
    "de": "Bestellung PP-17 ist verpackt|Verpackt und bereit für die Reise|Das ist drin|Versand|"
    "Donnerstag, 8. Oktober|Voraussichtlich bei dir|Freitag, 9. Oktober|Es ist ein "
    "Briefkastenpaket, du musst dafür nicht zu Hause bleiben.",
    "fr": "La commande PP-17 est emballée|Emballé et prêt pour le voyage|Contenu du colis|"
    "Expédition|Jeudi 8 octobre|Livraison prévue|Vendredi 9 octobre|C’est un petit colis boîte "
    "aux lettres, vous n’avez pas besoin de rester chez vous.",
}


@patch(
    "notifications.services.verzendmail_tekst.timezone",
    MagicMock(**{"localdate.return_value": DINSDAG}),
)
class IngepaktmailTaalTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        Customer = type(self.customer)
        Customer.objects.filter(pk=self.customer.pk).update(name="")  # aanhef zonder naam
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="delivery",
            shipping_method="brievenbuspakje",
            delivery_date=date(2026, 10, 8),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("2"),
            order_number="PP-17",
        )
        product = Product.objects.create(tenant=self.tenant, name="Speculaas")
        OrderLine.objects.create(order=self.order, product=product, quantity=2, unit_price=1)
        OrderLine.objects.create(order=self.order, product=product, quantity=1, unit_price=1)

    def test_in_de_mailtaal(self) -> None:
        for taal, regel in VERWACHT.items():
            with self.subTest(taal=taal), presentatietaal(taal):
                html = render_order_ingepakt(self.tenant.pk, {"order_id": self.order.pk})[1]
                html = re.sub(r"[ \t\n]+", " ", html)
                for zin in regel.split("|"):
                    self.assertIn(zin, html)

    def test_dagkoppen_en_terugvallen(self) -> None:
        with translation.override("de"):
            self.assertEqual(
                dagkoppen(self.order), ("Donnerstag, 8. Oktober", "Freitag, 9. Oktober")
            )
        Order.objects.filter(pk=self.order.pk).update(delivery_date=DINSDAG)
        self.order.refresh_from_db()
        with translation.override("en"):
            self.assertEqual(dagkoppen(self.order), ("Today", "Tomorrow"))
        self.assertEqual(dagkoppen(self.order), ("Vandaag", "Morgen"))
        # Zonder klantnaam en met twee regels: opsomming en aanhef in de taal van de tekst.
        self.assertEqual(mail_waarden(self.order, taal="en")["voornaam"], "there")
        self.assertEqual(mail_waarden(self.order)["voornaam"], "daar")
        self.assertEqual(
            mail_waarden(self.order, taal="fr")["inhoud"], "2x Speculaas et 1x Speculaas"
        )
        self.assertEqual(mail_waarden(self.order)["inhoud"], "2x Speculaas en 1x Speculaas")
