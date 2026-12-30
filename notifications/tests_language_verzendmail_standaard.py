"""Verzendmails bij post: standaardtekst en dagwoorden in de mailtaal; een eigen tekst zonder
vertaling houdt NL-dagwoorden (76T016, besluit productowner 2026-11-17)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from core.translation_content import object_source_hash
from notifications.context.verzendmails import build_order_ingepakt_context, post_onderweg_tekst
from notifications.models import Verzendmails
from notifications.translation_models import VerzendmailsTranslation
from orders.models import Order, OrderLine
from products.models import Product

DINSDAG = date(2026, 10, 6)
INGEPAKT = {
    "nl": "Anna, je bestelling zit in de doos|Hoi Anna,|Net met zorg in de doos: 2x Speculaas. We "
    "versturen hem op donderdag 8 oktober, dus naar verwachting ligt hij op vrijdag 9 oktober bij "
    "je.",
    "en": "Anna, your order is in the box|Hi Anna,|Packed with care just now: 2x Speculaas. We "
    "will send it on Thursday 8 October, so it should be with you on Friday 9 October.",
    "de": "Anna, deine Bestellung ist im Karton|Hallo Anna,|Gerade mit Sorgfalt in den Karton "
    "gepackt: 2x Speculaas. Wir verschicken es am Donnerstag, 8. Oktober, also ist es "
    "voraussichtlich am Freitag, 9. Oktober bei dir.",
    "fr": "Anna, votre commande est dans le carton|Bonjour Anna,|Tout juste emballé avec soin : 2x "
    "Speculaas. Nous l’expédions le jeudi 8 octobre, il devrait donc vous parvenir le vendredi 9 "
    "octobre.",
}
ONDERWEG = {
    "nl": "Je pakje is onderweg naar je toe|Het komt naar verwachting morgen bij je aan.",
    "en": "Your parcel is on its way to you|It should arrive tomorrow.",
    "de": "Dein Paket ist auf dem Weg zu dir|Es kommt voraussichtlich morgen bei dir an.",
    "fr": "Votre colis est en route vers vous|Il devrait vous parvenir demain.",
}


@patch(
    "notifications.services.verzendmail_tekst.timezone",
    MagicMock(**{"localdate.return_value": DINSDAG}),
)
class VerzendmailStandaardTaalTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Anna de Vries"
        self.customer.save(update_fields=["name"])
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="delivery",
            shipping_method="pakket",
            delivery_date=date(2026, 10, 8),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("2"),
            order_number="PP-16",
        )
        product = Product.objects.create(tenant=self.tenant, name="Speculaas")
        OrderLine.objects.create(order=self.order, product=product, quantity=2, unit_price=1)

    def test_standaard_in_de_mailtaal(self) -> None:
        for taal, regel in INGEPAKT.items():
            onderwerp, aanhef, tekst = regel.split("|")
            with self.subTest(taal=taal), translation.override(taal):
                context = build_order_ingepakt_context(self.order)
                self.assertEqual(context["subject"], onderwerp)
                self.assertEqual(context["aanhef"], aanhef)
                self.assertIn(tekst, str(context["tekst_html"]))
                onderweg_kop, onderweg_zin = ONDERWEG[taal].split("|")
                onderweg = post_onderweg_tekst(self.order)
                self.assertEqual(onderweg["subject"], onderweg_kop)
                self.assertIn(onderweg_zin, str(onderweg["tekst_html"]))

    def test_eigen_tekst_zonder_vertaling_houdt_nl_dagwoorden(self) -> None:
        Verzendmails.objects.create(
            tenant=self.tenant,
            ingepakt_onderwerp="Ingepakt, verzonden {verzenddag}",
            ingepakt_tekst="We versturen {verzenddag}.",
        )
        with translation.override("de"):
            context = build_order_ingepakt_context(self.order)
        self.assertEqual(context["subject"], "Ingepakt, verzonden op donderdag 8 oktober")
        self.assertIn("We versturen op donderdag 8 oktober.", str(context["tekst_html"]))

    def test_eigen_tekst_met_vertaling_volgt_de_mailtaal(self) -> None:
        instelling = Verzendmails.objects.create(
            tenant=self.tenant, ingepakt_tekst="We versturen {verzenddag}."
        )
        VerzendmailsTranslation.objects.create(
            tenant=self.tenant,
            verzendmails=instelling,
            field="ingepakt_tekst",
            language="de",
            text="Wir verschicken {verzenddag}.",
            translation_version=1,
            source_hash=object_source_hash(instelling, "verzendmails", "ingepakt_tekst"),
        )
        with translation.override("de"):
            context = build_order_ingepakt_context(self.order)
        self.assertIn("Wir verschicken am Donnerstag, 8. Oktober.", str(context["tekst_html"]))
        self.assertEqual(context["subject"], INGEPAKT["de"].split("|")[0])
