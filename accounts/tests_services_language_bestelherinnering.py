"""Bestelherinnering in de taal van de klant (77T017); NL woordelijk gelijk."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import override_settings
from django.utils import translation

from accounts.models import CustomerAccount
from accounts.services import send_order_reminder
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from products.models import Product, ProductPrice

ADRES = "klant@example.com"
# Onderwerp | preheader | banner | zin | knop | contactkop
VERWACHT = {
    "nl": "Tijd om te bestellen bij {b}!|Hé Klant, vergeet je niet te bestellen?|Bestelherinnering|Hoi "
    "Klant, dit is je bestelherinnering van {b}. Bestel vandaag zodat je bestelling vrijdag 7 juni "
    "voor je klaarligt!|Bestel direct|Vragen? Neem contact op",
    "en": "Time to order from {b}!|Hi Klant, did you remember to order?|Order reminder|Hi Klant, "
    "this is your order reminder from {b}. Order today so your order is ready for you on Friday 7 "
    "June!|Order now|Questions? Get in touch",
    "de": "Zeit, bei {b} zu bestellen!|Hallo Klant, hast du ans Bestellen gedacht?|"
    "Bestellerinnerung|Hallo Klant, das ist deine Bestellerinnerung von {b}. Bestelle heute, damit "
    "deine Bestellung am Freitag, 7. Juni für dich bereitliegt!|Jetzt bestellen|Fragen? Melde dich "
    "bei uns",
    "fr": "C’est le moment de commander chez {b} !|Bonjour Klant, avez-vous pensé à commander ?|"
    "Rappel de commande|Bonjour Klant, voici votre rappel de commande de {b}. Commandez aujourd’hui "
    "pour que votre commande soit prête le vendredi 7 juin !|Commander maintenant|Des questions ? "
    "Contactez-nous",
}


@override_settings(MAIL_CONTEXT_EMISSION=True)
@patch("orders.services.available_dates.get_available_dates", return_value=[date(2030, 6, 7)])
class BestelherinneringTaalTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.company_phone = "0612345678"  # contactblok met kop
        self.tenant.save(update_fields=["language_pack", "company_phone"])
        user = User.objects.create_user(username=ADRES, email=ADRES, password="geheim-123")
        self.klant = Customer.objects.create(tenant=self.tenant, name="Klant Een", email=ADRES)
        self.account = CustomerAccount.objects.create(
            user=user, customer=self.klant, tenant=self.tenant, is_active=True
        )

    def _verstuur(self, taal: str) -> tuple[str, str]:
        Customer.objects.filter(pk=self.klant.pk).update(language_preference=taal)
        self.account.customer.refresh_from_db()
        mail.outbox.clear()
        with translation.override("de" if taal != "de" else "en"):
            self.assertTrue(send_order_reminder(self.account))
        bericht = mail.outbox[-1]
        assert isinstance(bericht, EmailMultiAlternatives)
        return str(bericht.subject), re.sub(r"[ \t\n]+", " ", str(bericht.alternatives[0][0]))

    def test_in_de_taal_van_de_klant(self, _datums: object) -> None:
        for taal, regel in VERWACHT.items():
            onderwerp, *zinnen = regel.format(b=self.tenant.name).split("|")
            with self.subTest(taal=taal):
                kop, html = self._verstuur(taal)
                self.assertEqual(kop, onderwerp)
                for zin in zinnen:
                    self.assertIn(zin, html)
                self.assertIn(f'<html lang="{taal}"', html)

    def test_productprijs_in_de_notatie_van_de_mailtaal(self, _datums: object) -> None:
        """'In de schijnwerpers': prijs als bedrag van de mailtaal, NL met komma (76T018)."""
        product = Product.objects.create(
            tenant=self.tenant,
            name="Spelt",
            vat_category=self.vat_laag,
            is_active=True,
            is_featured=True,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("10.00")
        )
        verwacht = {
            "nl": "&euro;&nbsp;10,90<",
            "en": "€10.90<",
            "de": "10,90\u00a0€<",
            "fr": "10,90\u00a0€<",
        }
        for taal, prijs in verwacht.items():
            with self.subTest(taal=taal):
                _kop, html = self._verstuur(taal)
                self.assertIn(prijs, html)
                self.assertNotIn("10.90" if taal != "en" else "10,90", html)

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_zonder_uitrol_nl(self, _datums: object) -> None:
        kop, html = self._verstuur("fr")
        nl = VERWACHT["nl"].format(b=self.tenant.name).split("|")
        self.assertEqual(kop, nl[0])
        self.assertIn(nl[3], html)
