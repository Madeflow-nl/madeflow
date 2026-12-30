"""Open tafels van de kassa (balk en paneel) in vier talen (BO02T064)."""

from __future__ import annotations

import re

from django.test import override_settings

from kassa.tests_language_kastelling import TaalPaginaTests

OPEN_TAFELS = {
    "nl": [
        'aria-label="Open tafels sluiten">×</button>',
        '<h2 class="pos-section-title">Open tafels</h2>',
        "x-text=\"openTafels.length ? '%(aantal)s tafel(s)'.split('%(aantal)s').join(openTafels.length) : 'geen'\"",
        "<strong>De tafels konden niet geladen worden</strong>",
        ">Opnieuw proberen</button>",
        "<strong>Geen open tafels</strong>",
        "<span>Bestellen doe je op de Kassa-tab en dan Tafel opslaan.</span>",
        ":aria-label=\"'Tafel %(naam)s, %(bedrag)s'.split(",
        "x-cloak>open</span>",
        "x-text=\"'%(aantal)s bezet · %(bedrag)s open'.split(",
        ":aria-label=\"tafelsPaneelOpen ? 'Open tafels sluiten' : 'Open tafels tonen'\"",
        "'Tafel %(naam)s, %(bedrag)s. Toon open tafels'.split(",
    ],
    "en": [
        'aria-label="Close open tables">×</button>',
        '<h2 class="pos-section-title">Open tables</h2>',
        "x-text=\"openTafels.length ? '%(aantal)s table(s)'.split('%(aantal)s').join(openTafels.length) : 'none'\"",
        "<strong>The tables could not be loaded</strong>",
        ">Try again</button>",
        "<strong>No open tables</strong>",
        "<span>Take orders on the Till tab, then choose Save table.</span>",
        ":aria-label=\"'Table %(naam)s, %(bedrag)s'.split(",
        "x-cloak>open</span>",
        "x-text=\"'%(aantal)s occupied · %(bedrag)s open'.split(",
        ":aria-label=\"tafelsPaneelOpen ? 'Close open tables' : 'Show open tables'\"",
        "'Table %(naam)s, %(bedrag)s. Show open tables'.split(",
    ],
    "de": [
        'aria-label="Offene Tische schließen">×</button>',
        '<h2 class="pos-section-title">Offene Tische</h2>',
        "x-text=\"openTafels.length ? '%(aantal)s Tisch(e)'.split('%(aantal)s').join(openTafels.length) : 'keine'\"",
        "<strong>Die Tische konnten nicht geladen werden</strong>",
        ">Erneut versuchen</button>",
        "<strong>Keine offenen Tische</strong>",
        "<span>Bestellen kannst du im Tab Kasse und dann mit Tisch speichern.</span>",
        ":aria-label=\"'Tisch %(naam)s, %(bedrag)s'.split(",
        "x-cloak>offen</span>",
        "x-text=\"'%(aantal)s belegt · %(bedrag)s offen'.split(",
        ":aria-label=\"tafelsPaneelOpen ? 'Offene Tische schließen' : 'Offene Tische anzeigen'\"",
        "'Tisch %(naam)s, %(bedrag)s. Offene Tische anzeigen'.split(",
    ],
    "fr": [
        'aria-label="Fermer les tables ouvertes">×</button>',
        '<h2 class="pos-section-title">Tables ouvertes</h2>',
        "x-text=\"openTafels.length ? '%(aantal)s table(s)'.split('%(aantal)s').join(openTafels.length) : 'aucune'\"",
        "<strong>Impossible de charger les tables</strong>",
        ">Réessayer</button>",
        "<strong>Aucune table ouverte</strong>",
        "<span>Prenez les commandes dans l’onglet Caisse, puis choisissez Enregistrer la table.</span>",
        ":aria-label=\"'Table %(naam)s, %(bedrag)s'.split(",
        "x-cloak>ouverte</span>",
        "x-text=\"'%(aantal)s occupées · %(bedrag)s en cours'.split(",
        ":aria-label=\"tafelsPaneelOpen ? 'Fermer les tables ouvertes' : 'Afficher les tables ouvertes'\"",
        "'Table %(naam)s, %(bedrag)s. Afficher les tables ouvertes'.split(",
    ],
}


@override_settings(ALLOWED_HOSTS=["*"])
class OpenTafelsLanguageTests(TaalPaginaTests):
    """Balk en paneel Open tafels staan in het verkoopscherm (/)."""

    @staticmethod
    def compact(tekst: str) -> str:
        return re.sub(r"\s*([<>])\s*", r"\1", " ".join(tekst.split()))

    def test_open_tafels_in_vier_talen(self) -> None:
        for taal, teksten in OPEN_TAFELS.items():
            html = self.compact(self.pagina(taal, "/"))
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(self.compact(tekst), html)
                    if taal != "nl" and tekst not in OPEN_TAFELS["nl"]:
                        for nl in OPEN_TAFELS["nl"]:
                            if nl not in teksten:
                                self.assertNotIn(self.compact(nl), html)
