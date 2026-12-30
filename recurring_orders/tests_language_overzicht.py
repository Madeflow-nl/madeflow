"""Het herhalingen-overzicht van de backoffice in vier talen (BO04T076 en verder)."""

from __future__ import annotations

from core.models.audit_log import ActorType
from customers.models import Customer
from recurring_orders.models import ScheduleExtraLine
from recurring_orders.tests_language_hulp import HerhalingTaalTestCase

KOP = {
    "nl": (
        "Herhaal-bestellingen",
        "Alle vaste afspraken in deze bakkerij.",
        "Orders verschijnen 7 dagen voor de pickup-datum",
        ">Alleen actief<",
        ">Inclusief gestopt<",
        "Selecteer Proefklant Herhaling",
    ),
    "en": (
        "Recurring orders",
        "All recurring orders in this bakery.",
        "Orders appear 7 days before the collection date",
        ">Active only<",
        ">Including stopped<",
        "Select Proefklant Herhaling",
    ),
    "de": (
        "Wiederkehrende Bestellungen",
        "Alle wiederkehrenden Bestellungen in dieser Bäckerei.",
        "Bestellungen erscheinen 7 Tage vor dem Abholdatum",
        ">Nur aktive<",
        ">Einschließlich beendeter<",
        "Proefklant Herhaling auswählen",
    ),
    "fr": (
        "Commandes récurrentes",
        "Toutes les commandes récurrentes de cette boulangerie.",
        "Les commandes apparaissent 7 jours avant la date de retrait",
        ">Actives uniquement<",
        ">Y compris arrêtées<",
        "Sélectionner Proefklant Herhaling",
    ),
}
WACHT = {
    "nl": ("Wacht op bevestiging", "De klant moet de machtiging nog bevestigen", ">Gestopt<"),
    "en": ("Awaiting confirmation", "The customer still has to confirm the mandate", ">Stopped<"),
    "de": ("Wartet auf Bestätigung", "Der Kunde muss das Mandat noch bestätigen", ">Beendet<"),
    "fr": ("En attente de confirmation", "Le client doit encore confirmer le mandat", ">Arrêtée<"),
}
ALLEEN_NL = (
    ("Herhaal-bestellingen", "verschijnen", "Alleen actief", "Inclusief gestopt", "Selecteer "),
    ("Wacht op bevestiging", "moet de machtiging", ">Gestopt<"),
)


class OverzichtTaalTests(HerhalingTaalTestCase):
    def controleer(
        self, taal: str, url: str, regels: tuple[str, ...], weg: tuple[str, ...]
    ) -> None:
        html = self.pagina(taal, url)
        for regel in regels:
            with self.subTest(taal=taal, regel=regel):
                self.assertIn(regel, html)
        if taal != "nl":
            for tekst in weg:
                with self.subTest(taal=taal, nl=tekst):
                    self.assertNotIn(tekst, html)

    def test_kop_en_tabs_per_taal(self) -> None:
        for taal, regels in KOP.items():
            self.controleer(taal, "/herhalingen/", regels, ALLEEN_NL[0])

    def test_wachtend_en_gestopt_per_taal(self) -> None:
        for naam, actief, wacht in (("Wachtklant", False, True), ("Stopklant", False, False)):
            schedule = self.maak_schedule(Customer.objects.create(tenant=self.tenant, name=naam))
            schedule.is_active = actief
            schedule.awaiting_confirmation = wacht
            schedule.save(update_fields=["is_active", "awaiting_confirmation"])
        for taal, regels in WACHT.items():
            self.controleer(taal, "/herhalingen/?status=all", regels, ALLEEN_NL[1])


DEEL_2 = {
    "nl": (
        "+ eenmalig: 3x Brood",
        "Eenmalig erbij bij de volgende afhaal",
        "Aangemaakt door de bakkerij",
        "1 herhaal-afspraak",
        ">Betaalwijze wijzigen<",
        "Eerste afhaal weer op <span",
    ),
    "en": (
        "+ one-off: 3x Brood",
        "One-off extra with the next collection",
        "Created by the bakery",
        "1 recurring order",
        ">Change payment method<",
        "First collection again on <span",
    ),
    "de": (
        "+ einmalig: 3x Brood",
        "Einmaliger Zusatz bei der nächsten Abholung",
        "Von der Bäckerei erstellt",
        "1 wiederkehrende Bestellung",
        ">Zahlungsart ändern<",
        "Erste Abholung wieder am <span",
    ),
    "fr": (
        "+ ponctuel : 3x Brood",
        "Ajout ponctuel au prochain retrait",
        "Créée par la boulangerie",
        "1 commande récurrente",
        ">Modifier le mode de paiement<",
        "Premier retrait de nouveau le <span",
    ),
}
DEEL_2_NL = ("eenmalig", "Eenmalig", "Aangemaakt door", "herhaal-afspra", "Eerste afhaal")


class OverzichtRestTaalTests(HerhalingTaalTestCase):
    def test_chips_voet_en_modals_per_taal(self) -> None:
        ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.product,
            quantity=3,
            created_by_actor=ActorType.CUSTOMER,
        )
        for taal, regels in DEEL_2.items():
            html = self.pagina(taal, "/herhalingen/")
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in DEEL_2_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)

    def test_lege_lijst_per_taal(self) -> None:
        self.schedule.delete()
        verwacht = {
            "nl": "Nog geen vaste afspraken",
            "en": "No recurring orders yet",
            "de": "Noch keine wiederkehrenden Bestellungen",
            "fr": "Aucune commande récurrente pour l’instant",
        }
        for taal, regel in verwacht.items():
            html = self.pagina(taal, "/herhalingen/")
            with self.subTest(taal=taal):
                self.assertIn(regel, html)
                if taal != "nl":
                    self.assertNotIn("Nog geen vaste afspraken", html)
