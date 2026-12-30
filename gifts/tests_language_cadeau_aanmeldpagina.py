"""Aanmeldpagina van het cadeau in de paginataal (COMMIT_49T044).

Kop, uitleg, labels, knoppen en link van `signup.html` (aanmelden en opnieuw sturen) uit de
catalogus; de productnaam blijft letterlijk. NL woordelijk gelijk. "Het hele erf" is woordelijk
vertaald (farm, Hof, ferme), zoals in 49T039.
"""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone

from branding.models import BrandKit
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from gifts.models import GiftCampaign
from products.models import Product

AANMELDEN = {
    "nl": (
        "<h1> Een broodje als cadeautje </h1>",
        "Meld je aan voor berichten over het hele erf en ontvang één Krentenbol cadeau. De code is "
        "90 dagen geldig vanaf uitgifte. Geen account of extra aankoop nodig.",
        ">E-mailadres</label>",
        ">Je voornaam (mag, hoeft niet)</label>",
        "Vraag mijn cadeautje aan </button>",
        ">Je mail opnieuw aanvragen</a>",
    ),
    "en": (
        "<h1> A bread roll as a gift </h1>",
        "Sign up for news from the whole farm and receive one Krentenbol as a gift.",
        ">Email address</label>",
        ">Your first name (optional)</label>",
        "Request my gift </button>",
        ">Request your email again</a>",
    ),
    "de": (
        "Melde dich für Nachrichten vom ganzen Hof an und bekomme ein Krentenbol geschenkt.",
        ">Dein Vorname (freiwillig)</label>",
        "Mein Geschenk anfordern </button>",
    ),
    "fr": (
        "des nouvelles de toute la ferme et recevez un Krentenbol en cadeau.",
        ">Votre prénom (facultatif)</label>",
        "Demander mon cadeau </button>",
    ),
}
OPNIEUW = {
    "nl": (
        "<h1> Je mail opnieuw ontvangen </h1>",
        "Ja, stuur mijn mail opnieuw.",
        "Stuur mijn mail opnieuw </button>",
    ),
    "en": (
        "<h1> Receive your email again </h1>",
        "Yes, send my email again.",
        "Send my email again </button>",
    ),
    "de": ("<h1> Deine Mail noch einmal erhalten </h1>", "Ja, schick mir meine Mail noch einmal."),
    "fr": ("<h1> Recevoir à nouveau votre e-mail </h1>", "Renvoyer mon e-mail </button>"),
}
FOUT = {
    "nl": "<p>Controleer je invoer:</p>",
    "en": "<p>Please check what you entered:</p>",
    "de": "<p>Prüfe deine Eingaben:</p>",
    "fr": "<p>Vérifiez les informations saisies :</p>",
}


class CadeauAanmeldpaginaTalenTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()
        product = Product.objects.create(tenant=self.tenant, name="Krentenbol")
        campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            slug="gift",
            name="Cadeau",
            is_active=True,
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )
        self.host = self.tenant.get_shop_domain()
        self.origin = f"https://{self.host}"
        self.enterContext(
            override_settings(
                GIFT_PUBLIC_CAMPAIGNS={
                    self.host: {
                        "tenant_id": self.tenant.pk,
                        "campaign_id": campaign.pk,
                        "origins": [self.origin],
                    }
                }
            )
        )

    def pagina(self, taal: str, pad: str, data: str | None = None) -> str:
        client = Client(enforce_csrf_checks=True, HTTP_HOST=self.host, HTTP_ORIGIN=self.origin)
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response = client.get(pad, secure=True)
        if data is not None:
            response = client.post(
                pad,
                f"{data}&csrfmiddlewaretoken={client.cookies['csrftoken'].value}",
                content_type="application/x-www-form-urlencoded",
                secure=True,
            )
        return " ".join(response.content.decode().split())

    def test_aanmelden_en_opnieuw(self) -> None:
        for taal in AANMELDEN:
            with self.subTest(taal=taal):
                cache.clear()
                html = self.pagina(taal, "/cadeau/")
                for tekst in AANMELDEN[taal]:
                    self.assertIn(tekst, html)
                html = self.pagina(taal, "/cadeau/opnieuw/")
                for tekst in OPNIEUW[taal]:
                    self.assertIn(tekst, html)
                fout = self.pagina(taal, "/cadeau/", "email=geen-adres")
                self.assertIn(FOUT[taal], fout)
