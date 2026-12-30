"""Retour aanmelden op de statuspagina in de paginataal (75T003).

Knoppen, meldingen, velden en uitleg van `_retour_aanmelden.html` volgen de taal van de
pagina; de Alpine-teksten met een productnaam of aantal via de split/join-truc. NL gelijk.
"""

from __future__ import annotations

import re
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order

RETOUR = {
    "nl": (
        'Retour:<strong x-text="lopend.status_label">',
        '@click="betaal(lopend.id)">Betaal je retourlabel</button>',
        "Je retourlabel staat klaar.",
        'rel="noopener">Download het label (pdf)</a>',
        'aria-live="polite">Je retour is aangemeld.</p>',
        '<h2 class="retour-titel">Iets terugsturen</h2>',
        ":aria-label=\"'Aantal %(naam)s'.split('%(naam)s').join(regel.naam)\"",
        "x-text=\"'%(aantal)s stuks'.split('%(aantal)s').join(n)\"",
        'Waarom stuur je het terug?<span class="field-optional">(niet verplicht)</span>',
        "Heb je een retourcode van ons? (optioneel)</label>",
        "Je krijgt het aankoopbedrag terug zodra je pakket bij ons is.",
        ':disabled="!kanVersturen">Retour aanmelden</button>',
        '@click="open = false">Annuleren</button>',
    ),
    "en": (
        "Return:<strong",
        ">Pay for your return label</button>",
        "Your return label is ready.",
        ">Download the label (PDF)</a>",
        ">Your return has been registered.</p>",
        ">Send something back</h2>",
        "'Quantity %(naam)s'.split('%(naam)s')",
        "'%(aantal)s pcs'.split('%(aantal)s')",
        "Why are you sending it back?",
        "Do you have a return code from us? (optional)</label>",
        "You get the purchase amount back as soon as your parcel reaches us.",
        ">Register return</button>",
        ">Cancel</button>",
    ),
    "de": ("Rücksendung:<strong", ">Rücksendung anmelden</button>", ">Etwas zurückschicken</h2>"),
    "fr": ("Retour :<strong", ">Déclarer le retour</button>", ">Renvoyer un article</h2>"),
}


@override_settings(ALLOWED_HOSTS=["*"])
class RetourblokTaalTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("4.50"),
        )
        self.token = order.set_tracking_token()
        order.save()

    def html(self, language: str) -> str:
        """Zelfde normalisatie als `shop.tests_language_bestelstatus`."""
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get(f"/bestelling/{self.token}/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        html = re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))
        for code, teken in (("\\u0027", "'"), ("\\u0026", "&"), ("&#x27;", "'")):
            html = html.replace(code, teken)
        return html

    def test_retourblok_in_de_paginataal(self) -> None:
        for language, regels in RETOUR.items():
            html = self.html(language)
            for regel in regels:
                with self.subTest(language=language, regel=regel):
                    self.assertIn(regel, html)
