"""Startpagina bestellen (/bestellen/start/) in vier talen (tekstbatch 49T022)."""

from __future__ import annotations

import re

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, override_settings

from accounts.models import CustomerAccount
from branding.models import BrandKit
from core.test_base import TwoTenantTestCase
from products.models import PriceCategory

VERWACHT = {
    "nl": (
        "Kies hieronder je afhaallocatie en een dag, dan stellen we het assortiment voor je samen.",
        ">Heb je een account? Log dan hier in<",
        ">Wanneer wil je bestellen?<",
        '<span class="cal-weekday">Ma</span>',
        ">vandaag<",
        ">extra<",
        'aria-label="Bekijk assortiment zonder datum te kiezen">Eerst rondkijken<',
        ">Hoe werkt bestellen?<",
        'aria-label="Sluiten"',
        ">E-mailadres<",
        ">Wachtwoord vergeten?<",
        ">Bezig...<",
    ),
    "en": (
        "Choose your collection point and a day below, and we will put together the products for you.",
        ">Have an account? Log in here<",
        '<span class="cal-weekday">Mo</span>',
        'aria-label="View the products without choosing a date">Browse first<',
        ">How does ordering work?<",
    ),
    "de": (
        "Wähle unten deinen Abholort und einen Tag, dann stellen wir das Sortiment für dich zusammen.",
        ">Wann möchtest du bestellen?<",
    ),
    "fr": (">Vous avez un compte ? Connectez-vous ici<", ">Parcourir d’abord<"),
}


@override_settings(ALLOWED_HOSTS=["*"])
class BestelstartTalenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()

    def html(self, taal: str, client: Client | None = None, pad: str = "/bestellen/start/") -> str:
        client = client or Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response = client.get(pad, HTTP_HOST=self.TENANT_DOMAIN, follow=True)
        self.assertEqual(response.status_code, 200)
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", response.content.decode()))

    def test_vaste_tekst_in_vier_talen_nl_woordelijk(self) -> None:
        for taal, regels in VERWACHT.items():
            html = self.html(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_eigen_welkomstregel_van_de_bakker_blijft(self) -> None:
        brandkit = BrandKit.load(self.tenant)
        brandkit.order_welcome_line2 = "Bestel voor 12 uur, dan bakken we het morgen."
        brandkit.save()
        cache.clear()
        html = self.html("de")
        self.assertIn("Bestel voor 12 uur, dan bakken we het morgen.", html)
        self.assertNotIn("Wähle unten deinen Abholort", html)

    def test_zakelijke_klant_en_twee_deuren(self) -> None:
        zakelijk = PriceCategory.objects.create(tenant=self.tenant, slug="horeca", name="Horeca")
        self.customer.price_category = zakelijk
        self.customer.language_preference = "en"  # een ingelogde klant volgt zijn voorkeur
        self.customer.save(update_fields=["price_category", "language_preference"])
        klant = User.objects.create_user(username="k@example.com", password="Zeer-Geheim-2026")
        CustomerAccount.objects.create(user=klant, customer=self.customer, tenant=self.tenant)
        client = Client()
        client.force_login(klant)
        html = self.html("en", client)
        self.assertIn("Choose a day and we will put together the products for you.", html)
        self.assertIn(">Which day would you like to order for?<", html)
        self.price_category.fulfilment_mode = "pickup_and_delivery"
        self.price_category.bezorgdag_kiezen = False
        self.price_category.save()
        self.assertIn("Frisches Brot holst du bei uns ab, Mehl und Backzubehör", self.html("de"))
        html = self.html("fr", pad="/bestellen/deur/ophalen/")
        self.assertIn("Seulement besoin de farine ou d’articles de pâtisserie ?", html)
        self.assertIn(">Faites-le livrer chez vous<", html)
