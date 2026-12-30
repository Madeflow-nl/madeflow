"""Schil van de kassa (tabs, kop, zoekbalk) in vier talen (BO02T029 e.v.)."""

from __future__ import annotations

from django.test import override_settings

from kassa.tests_language_kastelling import TaalPaginaTests

SCHIL = {
    "nl": [
        "<title> Kassa - ",
        'aria-label="Kassa-navigatie"',
        'data-toptab="kassa">Kassa</button>',
        'data-toptab="orders">Orders</button>',
        'data-toptab="zaal"> Zaal <span class="k-modetab-teller"',
        "</span> Terug naar verkoop",
        'aria-label="Naar mijn profiel"',
        'data-orders-go="afhalen">Afhalen</button>',
        'data-orders-go="geschiedenis">Geschiedenis</button>',
        'placeholder="Zoek op naam of nummer..."',
        'aria-label="Zoek order"',
    ],
    "en": [
        "<title> Till - ",
        'aria-label="Till navigation"',
        'data-toptab="kassa">Till</button>',
        'data-toptab="orders">Orders</button>',
        'data-toptab="zaal"> Room <span class="k-modetab-teller"',
        "</span> Back to sales",
        'aria-label="To my profile"',
        'data-orders-go="afhalen">Collection</button>',
        'data-orders-go="geschiedenis">History</button>',
        'placeholder="Search by name or number..."',
        'aria-label="Search order"',
    ],
    "de": [
        "<title> Kasse - ",
        'aria-label="Kassen-Navigation"',
        'data-toptab="kassa">Kasse</button>',
        'data-toptab="orders">Bestellungen</button>',
        'data-toptab="zaal"> Gastraum <span class="k-modetab-teller"',
        "</span> Zurück zum Verkauf",
        'aria-label="Zu meinem Profil"',
        'data-orders-go="afhalen">Abholung</button>',
        'data-orders-go="geschiedenis">Verlauf</button>',
        'placeholder="Nach Name oder Nummer suchen..."',
        'aria-label="Bestellung suchen"',
    ],
    "fr": [
        "<title> Caisse - ",
        'aria-label="Navigation de la caisse"',
        'data-toptab="kassa">Caisse</button>',
        'data-toptab="orders">Commandes</button>',
        'data-toptab="zaal"> Salle <span class="k-modetab-teller"',
        "</span> Retour à la vente",
        'aria-label="Vers mon profil"',
        'data-orders-go="afhalen">Retrait</button>',
        'data-orders-go="geschiedenis">Historique</button>',
        'placeholder="Rechercher par nom ou numéro..."',
        'aria-label="Rechercher une commande"',
    ],
}

DATUMKIEZER = {
    "nl": [
        ">Datums laden...</p>",
        ">Datums laden lukte niet. Probeer opnieuw.</p>",
        'aria-label="Vorige maand"',
        'aria-label="Volgende maand"',
        '<span class="k-cal-weekday">Wo</span>',
        '<span class="k-cal-weekday">Zo</span>',
        "</i> beschikbaar</span>",
        "</i> gekozen</span>",
        "</i> gesloten</span>",
    ],
    "en": [
        ">Loading dates...</p>",
        ">Could not load the dates. Please try again.</p>",
        'aria-label="Previous month"',
        'aria-label="Next month"',
        '<span class="k-cal-weekday">We</span>',
        '<span class="k-cal-weekday">Su</span>',
        "</i> available</span>",
        "</i> selected</span>",
        "</i> closed</span>",
    ],
    "de": [
        ">Daten werden geladen...</p>",
        ">Die Daten konnten nicht geladen werden. Versuche es erneut.</p>",
        'aria-label="Vorheriger Monat"',
        'aria-label="Nächster Monat"',
        '<span class="k-cal-weekday">Mi</span>',
        '<span class="k-cal-weekday">So</span>',
        "</i> verfügbar</span>",
        "</i> gewählt</span>",
        "</i> geschlossen</span>",
    ],
    "fr": [
        ">Chargement des dates...</p>",
        ">Impossible de charger les dates. Veuillez réessayer.</p>",
        'aria-label="Mois précédent"',
        'aria-label="Mois suivant"',
        '<span class="k-cal-weekday">Me</span>',
        '<span class="k-cal-weekday">Di</span>',
        "</i> disponible</span>",
        "</i> choisi</span>",
        "</i> fermé</span>",
    ],
}


@override_settings(ALLOWED_HOSTS=["*"])
class ShellLanguageTests(TaalPaginaTests):
    """De schil staat om elk kassascherm; de pagina's erin volgen in latere batches."""

    def test_schil_in_vier_talen(self) -> None:
        self.controleer(SCHIL, "/")

    def test_datumkiezer_in_vier_talen(self) -> None:
        self.controleer(DATUMKIEZER, "/")
