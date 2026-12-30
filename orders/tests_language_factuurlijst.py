"""De factuurlijst in vier talen (BO04T092 en verder)."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

N = "‑"
KOP = {
    "nl": ("Genereer facturen", "Te factureren <span", 'title="Sorteren"', "Factuurnummer</button>")
    + ("> Te laat <span", f"nieuw{N}oud", f"hoog{N}laag", ">INC</span>", "Aanmaning staat klaar"),
    "en": ("Generate invoices", "To invoice <span", 'title="Sort"', "Invoice number</button>")
    + ("> Overdue <span", f"new{N}old", f"high{N}low", ">DD</span>", "Final reminder is ready"),
    "de": ("Rechnungen erstellen", "Zu fakturieren <span", 'title="Sortieren"')
    + ("Rechnungsnummer</button>", "> Überfällig <span", f"neu{N}alt", f"hoch{N}niedrig")
    + (">LS</span>", "Mahnung liegt bereit"),
    "fr": (
        "Générer les factures",
        "À facturer <span",
        'title="Trier"',
        "Numéro de facture</button>",
    )
    + ("> En retard <span", f"récent{N}ancien", f"élevé{N}faible", ">PA</span>")
    + ("Mise en demeure prête",),
}
ALLEEN_NL = ("Genereer facturen", "Te factureren <span", "Factuurnummer<", ">INC<", "Te laat <span")


@override_settings(ALLOWED_HOSTS=["*"])
class FactuurLijstKopTests(BestellingTaalTestCase):
    def test_kop_tabs_sortering_en_chips_per_taal(self) -> None:
        for taal, regels in KOP.items():
            html = self.pagina(taal, reverse("orders:invoice_list"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


MENU = {
    "nl": ("Herinnering sturen", "Aanmaning versturen", "Zelf overgemaakt", "PDF downloaden")
    + ("Geen facturen gevonden", "Niets blijft liggen", "Bestelling(en)", "Correctie op")
    + ("De aanmaning staat klaar.", "Factuur voor %(aantal)s bestellingen"),
    "en": ("Send payment reminder", "Send final reminder", "Transferred manually", "Download PDF")
    + ("No invoices found", "All caught up", "Order(s)", "Correction of")
    + ("The final reminder is ready.", "Invoice for %(aantal)s orders"),
    "de": ("Zahlungserinnerung senden", "Mahnung senden", "Manuell überwiesen", "PDF herunterladen")
    + ("Keine Rechnungen gefunden", "Alles erledigt", "Bestellung(en)", "Korrektur zu")
    + ("Die Mahnung liegt bereit.", "Rechnung für %(aantal)s Bestellungen"),
    "fr": ("Envoyer un rappel de paiement", "Envoyer la mise en demeure", "Viré manuellement")
    + ("Télécharger le PDF", "Aucune facture trouvée", "Tout est à jour", "Commande(s)")
    + ("Correction de", "La mise en demeure est prête.", "Facture pour %(aantal)s commandes"),
}
MENU_ALLEEN_NL = ("Herinnering sturen", "Zelf overgemaakt", "PDF downloaden", "Niets blijft liggen")


@override_settings(ALLOWED_HOSTS=["*"])
class FactuurLijstMenuEnPaneelTests(BestellingTaalTestCase):
    def test_menu_lege_staat_en_quickview_per_taal(self) -> None:
        for taal, regels in MENU.items():
            html = self.pagina(taal, reverse("orders:invoice_list"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in MENU_ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)
