"""De pagina Mislukte bestelpogingen in vier talen (BO04T015 en verder)."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from core.models import ActivityLog
from orders.tests_language_hulp import BestellingTaalTestCase
from products.models import Product

PAGINA = {
    "nl": (
        "Mislukte bestelpogingen</h1>",
        "Bekende klant",
        "Nieuwe gast",
        "Toon producten",
        "Mail klant",
        "Bel klant",
        ">Tijdlijn<",
        "1 poging van een bot niet getoond.",
        "Vandaag</a>",
        "Deze week</a>",
        "Alles</a>",
        "De beveiligingscontrole lukte niet.",
        "Het gekozen tijdsblok was vol.",
        "Product dat niet meer bestaat",
    ),
    "en": (
        "Failed order attempts</h1>",
        "Known customer",
        "New guest",
        "Show products",
        "Email customer",
        "Call customer",
        ">Timeline<",
        "1 attempt by a bot not shown.",
        "Today</a>",
        "This week</a>",
        "All</a>",
        "The security check failed.",
        "The chosen time slot was full.",
        "Product that no longer exists",
    ),
    "de": (
        "Fehlgeschlagene Bestellversuche</h1>",
        "Bekannter Kunde",
        "Neuer Gast",
        "Produkte anzeigen",
        "Kunden mailen",
        "Kunden anrufen",
        ">Zeitverlauf<",
        "1 Versuch eines Bots nicht angezeigt.",
        "Heute</a>",
        "Diese Woche</a>",
        "Alle</a>",
        "Die Sicherheitsprüfung ist fehlgeschlagen.",
        "Das gewählte Zeitfenster war voll.",
        "Produkt, das nicht mehr existiert",
    ),
    "fr": (
        "Tentatives de commande échouées</h1>",
        "Client connu",
        "Nouvel invité",
        "Afficher les produits",
        "Envoyer un e-mail au client",
        "Appeler le client",
        ">Chronologie<",
        "1 tentative d’un robot non affichée.",
        "Aujourd’hui</a>",
        "Cette semaine</a>",
        "Tout</a>",
        "Le contrôle de sécurité a échoué.",
        "Le créneau horaire choisi était complet.",
        "Produit qui n’existe plus",
    ),
}
ALLEEN_NL = (
    "Mislukte bestelpogingen",
    "Bekende klant",
    "Nieuwe gast",
    "Toon producten",
    "Mail klant",
    "Bel klant",
    ">Tijdlijn<",
    "niet getoond",
    "Vandaag</a>",
    "Deze week</a>",
    "Alles</a>",
    "beveiligingscontrole",
    "tijdsblok was vol",
    "Product dat niet meer bestaat",
    "Klanten die op bestellen",
)


@override_settings(ALLOWED_HOSTS=["*"])
class MisluktePogingenTaalTests(BestellingTaalTestCase):
    def test_pagina_per_taal(self) -> None:
        klant = self.maak_bestelling().customer
        product = Product.objects.create(name="Proefbrood", tenant=self.tenant)
        ActivityLog.objects.create(
            tenant=self.tenant,
            action="bestelpoging_geweigerd",
            target_type="customer",
            target_id=klant.pk,
            changes={"reden": "botcontrole", "regels": [{"product_id": product.pk, "aantal": 2}]},
        )
        ActivityLog.objects.create(
            tenant=self.tenant,
            action="bestelpoging_geweigerd",
            target_type="customer",
            target_id=klant.pk,
            changes={"reden": "tijdslot_vol", "regels": [{"product_id": 999999, "aantal": 1}]},
        )
        ActivityLog.objects.create(
            tenant=self.tenant,
            action="bestelpoging_geweigerd",
            target_type="bestelpoging",
            changes={
                "reden": "botcontrole",
                "naam": "Gastje",
                "email": "gast@example.nl",
                "telefoon": "0611111111",
            },
        )
        ActivityLog.objects.create(
            tenant=self.tenant,
            action="bestelpoging_bot",
            target_type="bestelpoging",
            changes={"reden": "botcontrole"},
        )
        url = reverse("orders:mislukte_pogingen") + "?periode=alles"
        for taal, regels in PAGINA.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)
