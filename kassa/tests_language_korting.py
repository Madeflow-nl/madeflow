"""Korting- en actiecodevenster van de kassa in vier talen (BO15T001 e.v.)."""

from __future__ import annotations

from django.test import override_settings

from kassa.tests_language_kastelling import TaalPaginaTests

# Het venster "Korting geven", het blad "Actiecode of waardebon" en de kortingsregel (BO15T001, BO15T002).
VENSTERS = {
    "nl": [
        'id="k-korting-titel">Korting geven</h2>',
        "<small>bedrag</small>",
        "<small>procent</small>",
        '@click="kmToepassen()">Toepassen</button>',
        'id="k-code-titel">Actiecode of waardebon</h2>',
        "Tik de code van de bon of uit de mail in.",
        'for="k-korting-code">Actiecode</label>',
        'for="k-korting-mail">E-mail van de klant (mag leeg)</label>',
        'placeholder="voor één keer per adres, niet verplicht"',
        "'alleen over producten'",
        'aria-label="Korting verwijderen"',
    ],
    "en": [
        'id="k-korting-titel">Give discount</h2>',
        "<small>amount</small>",
        "<small>percent</small>",
        '@click="kmToepassen()">Apply</button>',
        'id="k-code-titel">Promo code or voucher</h2>',
        "Enter the code from the voucher or from the email.",
        'for="k-korting-code">Promo code</label>',
        'for="k-korting-mail">Customer’s email (can be left empty)</label>',
        'placeholder="once per address, not required"',
        "'products only'",
        'aria-label="Remove discount"',
    ],
    "de": [
        'id="k-korting-titel">Rabatt geben</h2>',
        "<small>Betrag</small>",
        "<small>Prozent</small>",
        '@click="kmToepassen()">Anwenden</button>',
        'id="k-code-titel">Aktionscode oder Gutschein</h2>',
        "Gib den Code vom Gutschein oder aus der E-Mail ein.",
        'for="k-korting-code">Aktionscode</label>',
        'for="k-korting-mail">E-Mail des Kunden (darf leer bleiben)</label>',
        'placeholder="einmal pro Adresse, nicht erforderlich"',
        "'nur auf Produkte'",
        'aria-label="Rabatt entfernen"',
    ],
    "fr": [
        'id="k-korting-titel">Accorder une réduction</h2>',
        "<small>montant</small>",
        "<small>pourcentage</small>",
        '@click="kmToepassen()">Appliquer</button>',
        'id="k-code-titel">Code promo ou bon</h2>',
        "Saisissez le code du bon ou de l’e-mail.",
        'for="k-korting-code">Code promo</label>',
        'for="k-korting-mail">E-mail du client (peut rester vide)</label>',
        'placeholder="une fois par adresse, facultatif"',
        "'sur les produits uniquement'",
        'aria-label="Retirer la réduction"',
    ],
}


# De tegels in de productkiezer en de knoppen op Afhalen (BO15T002).
TEGELS = {
    "nl": [
        'class="pos-tile-diversen-label">Code</span>',
        '<small class="k-korting-tegel-sub">actiecode of bon</small>',
        "'Er staat al een korting op deze verkoop.'",
        'class="pos-tile-diversen-label">Korting</span>',
        '<small class="k-korting-tegel-sub">€ of %</small>',
        ">Code (actiecode of bon)</span>",
        ">Korting (€ of %)</span>",
        ">Korting € of %</button>",
        "'%(korting)s staat erop'.split('%(korting)s').join(openOrder._korting || 'Een korting')",
    ],
    "en": [
        'class="pos-tile-diversen-label">Code</span>',
        '<small class="k-korting-tegel-sub">promo code or voucher</small>',
        "'This sale already has a discount.'",
        'class="pos-tile-diversen-label">Discount</span>',
        '<small class="k-korting-tegel-sub">€ or %</small>',
        ">Code (promo code or voucher)</span>",
        ">Discount (€ or %)</span>",
        ">Discount € or %</button>",
        "'%(korting)s applied'.split('%(korting)s').join(openOrder._korting || 'A discount')",
    ],
    "de": [
        'class="pos-tile-diversen-label">Code</span>',
        '<small class="k-korting-tegel-sub">Aktionscode oder Gutschein</small>',
        "'Für diesen Verkauf gibt es bereits einen Rabatt.'",
        'class="pos-tile-diversen-label">Rabatt</span>',
        '<small class="k-korting-tegel-sub">€ oder %</small>',
        ">Code (Aktionscode oder Gutschein)</span>",
        ">Rabatt (€ oder %)</span>",
        ">Rabatt € oder %</button>",
        "'%(korting)s wurde angewendet'.split('%(korting)s').join(openOrder._korting || 'Ein Rabatt')",
    ],
    "fr": [
        'class="pos-tile-diversen-label">Code</span>',
        '<small class="k-korting-tegel-sub">code promo ou bon</small>',
        "'Cette vente a déjà une réduction.'",
        'class="pos-tile-diversen-label">Réduction</span>',
        '<small class="k-korting-tegel-sub">€ ou %</small>',
        ">Code (code promo ou bon)</span>",
        ">Réduction (€ ou %)</span>",
        ">Réduction € ou %</button>",
        "'%(korting)s est appliquée'.split('%(korting)s').join(openOrder._korting || 'Une réduction')",
    ],
}


@override_settings(ALLOWED_HOSTS=["*"])
class KortingLanguageTests(TaalPaginaTests):
    def controleer_pagina(self, pagina: dict[str, list[str]]) -> None:
        for taal, teksten in pagina.items():
            html = self.pagina(taal, "/")
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(" ".join(tekst.split()), html)
            if taal != "nl":
                for nl in pagina["nl"]:
                    if nl not in teksten:
                        with self.subTest(taal=taal, weg=nl):
                            self.assertNotIn(" ".join(nl.split()), html)

    def test_vensters_in_vier_talen(self) -> None:
        self.controleer_pagina(VENSTERS)

    def test_tegels_en_afhaalknoppen_in_vier_talen(self) -> None:
        self.controleer_pagina(TEGELS)

    def test_offline_balk_in_vier_talen(self) -> None:
        """De staart van de offline-balk (BO15T008) staat in de taal van de medewerker."""
        staart = {
            "nl": "Afrekenen met contant of pin zonder terminal kan gewoon: de kassa bewaart de verkoop.",
            "en": "Checking out with cash or card without a terminal works as normal: the till saves the sale.",
            "de": "Bezahlen mit Bargeld oder Karte ohne Terminal ist weiterhin möglich: Die Kasse speichert den Verkauf.",
            "fr": "Vous pouvez toujours encaisser en espèces ou par carte sans terminal : la caisse conserve la vente.",
        }
        for taal, tekst in staart.items():
            with self.subTest(taal=taal):
                self.assertIn(f'data-offline-staart="{tekst}"', self.pagina(taal, "/"))
                if taal != "nl":
                    self.assertNotIn(staart["nl"], self.pagina(taal, "/"))
