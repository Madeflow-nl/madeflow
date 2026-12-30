"""Doorgeefpagina van het cadeau in de paginataal: voorbeeld en verstuurd (COMMIT_49T040).

Tabtitel, foto-alt, kicker, voorbeeldstap en de staten na het doorgeven als hele zinnen; de
voornaam en het adres van de ontvanger blijven letterlijk (en geëscapet). NL woordelijk gelijk.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone

from branding.models import BrandKit
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.credentials import make_gift_token
from gifts.services.signup import request_gift_signup
from gifts.tests_services_referral import route_config
from products.models import Product

VOORBEELD = {
    "nl": (
        "<title> Geef een broodje door",
        'alt="Een broodje met een gouden strik"',
        "Een klein gebaar kan verder rijzen",
        "Zo krijgt Anne het",
        "We sturen deze mail naar anne-nl@example.com. De code en links hieronder zijn een "
        "voorbeeld; Anne krijgt een eigen code.",
        'title="Voorbeeld van de cadeaumail"',
        "Verstuur naar Anne",
        ">Iets aanpassen</a>",
    ),
    "en": (
        "<title> Pass on a bread roll",
        'alt="A bread roll with a golden bow"',
        "This is what Anne will receive",
        "We will send this email to anne-en@example.com.",
        'title="Preview of the gift email"',
        "Send to Anne",
        ">Change something</a>",
    ),
    "de": ("So bekommt Anne es", "An Anne senden", ">Etwas ändern</a>"),
    "fr": ("Voici ce que Anne va recevoir", "Envoyer à Anne", "recevra son propre code."),
}
VERSTUURD = {
    "nl": (
        "Je cadeautje is onderweg",
        "Anne krijgt zo een mail met een eigen cadeaucode.",
        ">Naar de webshop</a>",
        "Je hebt je cadeautje al doorgegeven",
        "Je kunt één cadeaubroodje doorgeven, en dat heb je al gedaan.",
    ),
    "en": (
        "Your gift is on its way",
        "Anne will shortly receive an email with their own gift code.",
        ">To the webshop</a>",
        "You have already passed on your gift",
    ),
    "de": ("Dein Geschenk ist unterwegs", "Du hast dein Geschenk schon weitergegeben"),
    "fr": ("Votre cadeau est en route", "Vous pouvez offrir un petit pain cadeau"),
}


class CadeauDoorgevenTalenTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        self.tenant.email_provider, self.tenant.sender_domain = "postmark", "mail.example.com"
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()
        product = Product.objects.create(tenant=self.tenant, name="Brood")
        self.campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            slug="gift",
            name="Cadeau",
            is_active=True,
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )
        self.enterContext(
            override_settings(
                GIFT_REFERRAL_ROUTES=route_config(self.tenant, self.campaign),
                POSTMARK_SERVER_TOKEN="local-test-only",
            )
        )

    def gever(self, email: str) -> str:
        result = request_gift_signup(
            self.tenant, self.campaign.pk, email, newsletter_requested=True, first_name="Sam"
        )
        assert result.grant_id is not None
        grant = GiftGrant.objects.get(tenant=self.tenant, pk=result.grant_id)
        return f"/cadeau/doorgeven/{make_gift_token(self.tenant, grant.pk, purpose='share')}/"

    def browser(self, taal: str) -> Client:
        host = self.tenant.get_shop_domain()
        client = Client(enforce_csrf_checks=True, HTTP_HOST=host, HTTP_ORIGIN=f"https://{host}")
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        return client

    def post(self, client: Client, url: str, data: dict[str, str]) -> Any:
        payload = {**data, "csrfmiddlewaretoken": client.cookies["csrftoken"].value}
        return client.post(
            url, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True
        )

    def controleer(self, taal: str, html: str, teksten: tuple[str, ...]) -> None:
        html = " ".join(html.split())
        for tekst in teksten:
            with self.subTest(taal=taal, tekst=tekst):
                self.assertIn(tekst, html)

    def test_voorbeeld_verstuurd_en_al_doorgegeven(self) -> None:
        for taal in VOORBEELD:
            # Eén ontvanger per taal: een adres krijgt maar één keer een cadeau.
            data = {"email": f"anne-{taal}@example.com", "giver_name": "Sam", "first_name": "Anne"}
            url = self.gever(f"sam-{taal}@example.com")
            client = self.browser(taal)
            client.get(url, secure=True)
            voorbeeld = self.post(client, url + "voorbeeld/", data).content.decode()
            self.controleer(taal, voorbeeld, VOORBEELD[taal])
            verstuurd = self.post(client, url, {**data, "send_requested": "true"})
            al = client.get(url, secure=True)
            self.controleer(taal, (verstuurd.content + al.content).decode(), VERSTUURD[taal])
