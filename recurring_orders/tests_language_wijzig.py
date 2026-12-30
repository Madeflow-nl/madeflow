"""De wijzig-modal van een vaste bestelling in vier talen (BO04T086 en verder)."""

from __future__ import annotations

from recurring_orders.tests_language_hulp import HerhalingTaalTestCase

MODAL = {
    "nl": (
        "Vaste bestelling wijzigen: Proefklant Herhaling",
        "Vaste bestelling opslaan",
        "Eén %(naam)s minder",
        ">Elke hoeveel dagen<",
        ">Volgende keer<",
        ">Opnieuw laden<",
        "Op die dag kan de klant niet afhalen",
    ),
    "en": (
        "Edit recurring order: Proefklant Herhaling",
        "Save recurring order",
        "One %(naam)s less",
        ">Every how many days<",
        ">Next time<",
        ">Reload<",
        "The customer cannot collect on that day",
    ),
    "de": (
        "Wiederkehrende Bestellung bearbeiten: Proefklant Herhaling",
        "Wiederkehrende Bestellung speichern",
        "Ein %(naam)s weniger",
        ">Alle wie viele Tage<",
        ">Nächstes Mal<",
        ">Neu laden<",
        "An diesem Tag kann der Kunde",
    ),
    "fr": (
        "Modifier la commande récurrente : Proefklant Herhaling",
        "Enregistrer la commande récurrente",
        "Un %(naam)s de moins",
        ">Tous les combien de jours<",
        ">La prochaine fois<",
        ">Recharger<",
        "Le client ne peut pas retirer sa commande ce jour-là",
    ),
}
ALLEEN_NL = (
    "Vaste bestelling",
    "Elke hoeveel dagen",
    "Volgende keer",
    "Opnieuw laden",
    "Op die dag",
)


class WijzigModalTaalTests(HerhalingTaalTestCase):
    def test_modal_per_taal(self) -> None:
        url = f"/herhalingen/{self.schedule.pk}/wijzigen/"
        for taal, regels in MODAL.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)
