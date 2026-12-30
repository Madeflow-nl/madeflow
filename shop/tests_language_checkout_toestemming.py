"""Toestemmingsvink van de checkout in vier talen (juridische batch 61T031, besluit productowner 2026-11-18).

De zin bij het vinkje komt uit `consent_text_for` in de paginataal; de fout zonder vinkje staat
in de JS-catalogus en, als vangnet op de server, in de django-catalogus (zelfde msgid).
"""

from __future__ import annotations

import gettext
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, SimpleTestCase, override_settings
from django.utils import translation

from accounts.models import CustomerAccount
from api.serializers.webshop_order import RecurringCheckoutIntentInputSerializer
from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation
from products.models import Product, ProductPrice

ZIN = {
    "nl": "Ik geef {naam} toestemming om maandelijks automatisch af te schrijven voor mijn vaste bestelling.",
    "en": "I authorise {naam} to debit my account automatically every month for my recurring order.",
    "de": "Ich ermächtige {naam}, für meine wiederkehrende Bestellung monatlich per Lastschrift von meinem Konto einzuziehen.",
    "fr": "J’autorise {naam} à prélever automatiquement chaque mois sur mon compte le montant de ma commande récurrente.",
}
FOUT = {
    "nl": "Vink dit aan om je vaste bestelling te starten.",
    "en": "Tick this box to start your recurring order.",
    "de": "Setze hier ein Häkchen, um deine wiederkehrende Bestellung zu starten.",
    "fr": "Cochez cette case pour démarrer votre commande récurrente.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class ToestemmingsvinkPaginaTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "test.localhost"
        self.tenant.domain_verified = True
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.fulfilment_mode = "pickup_only"
        self.tenant.save(
            update_fields=["domain", "domain_verified", "language_pack", "fulfilment_mode"]
        )
        gebruiker = User.objects.create_user(username="vinkklant", password="pw")
        CustomerAccount.objects.create(
            user=gebruiker,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
        )
        # Zoals `shop.tests_checkout_recurring`: met afhaalpunt en product toont de checkout
        # het blok van de vaste bestelling.
        PickupLocation.objects.create(tenant=self.tenant, name="Bakkerij", address="Teststraat 1")
        product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            sku="DS001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("4.50")
        )
        self.client = Client()
        self.client.login(username="vinkklant", password="pw")

    def test_zin_bij_het_vinkje_in_de_paginataal(self) -> None:
        for taal, zin in ZIN.items():
            with self.subTest(taal=taal):
                self.customer.language_preference = taal
                self.customer.save(update_fields=["language_preference"])
                self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
                html = self.client.get("/bestellen/", HTTP_HOST="test.localhost").content.decode()
                self.assertIn(zin.format(naam=self.tenant.name), html)

    def test_serverfout_zonder_vinkje_in_de_taal(self) -> None:
        data = {
            "frequency": "weekly",
            "start_date": (date.today() + timedelta(days=14)).isoformat(),
            "payment_method": "direct_debit",
        }
        for taal, fout in FOUT.items():
            with self.subTest(taal=taal), translation.override(taal):
                serializer = RecurringCheckoutIntentInputSerializer(data=data)
                self.assertFalse(serializer.is_valid())
                self.assertEqual(serializer.errors["direct_debit_consent"], [fout])


class ToestemmingsfoutJsCatalogusTests(SimpleTestCase):
    def test_js_catalogus_in_drie_talen(self) -> None:
        for taal in ("en", "de", "fr"):
            with self.subTest(taal=taal):
                catalogus = gettext.translation(
                    "djangojs", localedir=Path(settings.BASE_DIR) / "locale", languages=[taal]
                )
                self.assertEqual(catalogus.gettext(FOUT["nl"]), FOUT[taal])
