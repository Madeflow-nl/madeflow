"""Het zijpaneel van een vaste bestelling in vier talen (BO04T081 en verder)."""

from __future__ import annotations

from datetime import date

from django.urls import reverse

from core.models.audit_log import ActorType
from recurring_orders.models import ScheduleExtraLine, ScheduleOrderLink
from recurring_orders.tests_closure_skip import _make_template_order
from recurring_orders.tests_language_hulp import HerhalingTaalTestCase

PANEEL = {
    "nl": (
        "Volgende pickup",
        ">Aangemaakt door<",
        ">Loopt tot<",
        "Doorlopend, geen einddatum",
        "Naar de klantkaart →",
        "Vaste inhoud, elke zaterdag",
        ">Afhaalpunt<",
    ),
    "en": (
        "Next collection",
        ">Created by<",
        ">Runs until<",
        "Ongoing, no end date",
        "Go to the customer card →",
        "Recurring contents, every Saturday",
        ">Collection point<",
    ),
    "de": (
        "Nächste Abholung",
        ">Erstellt von<",
        ">Läuft bis<",
        "Fortlaufend, kein Enddatum",
        "Zur Kundenkarte →",
        "Fester Inhalt, jeden Samstag",
        ">Abholstelle<",
    ),
    "fr": (
        "Prochain retrait",
        ">Créée par<",
        ">Jusqu’au<",
        "En continu, sans date de fin",
        "Vers la fiche client →",
        "Contenu récurrent, chaque samedi",
        ">Point de retrait<",
    ),
}
ALLEEN_NL = (
    "Volgende pickup",
    "Aangemaakt door",
    "Loopt tot",
    "Doorlopend",
    "Naar de klantkaart",
    ">Afhaalpunt<",
)


class PaneelTaalTests(HerhalingTaalTestCase):
    def test_paneel_per_taal(self) -> None:
        url = reverse("recurring-quickview", kwargs={"pk": self.schedule.pk})
        for taal, regels in PANEEL.items():
            html = self.pagina(taal, url).replace("&rarr;", "→")
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


LEVERINGEN = {
    "nl": (
        "Klaar voor de bakkerij",
        "1 product",
        ">Eenmalig erbij<",
        "komt in de bestelling van",
        'aria-label="Haal Brood weg"',
    ),
    "en": (
        "Ready for the bakery",
        "1 product",
        ">One-off extra<",
        "goes into the order of",
        'aria-label="Remove Brood"',
    ),
    "de": (
        "Bereit für die Bäckerei",
        "1 Produkt",
        ">Einmaliger Zusatz<",
        "kommt in die Bestellung vom",
        'aria-label="Brood entfernen"',
    ),
    "fr": (
        "Prêtes pour la boulangerie",
        "1 produit",
        ">Ajout ponctuel<",
        "sera dans la commande du",
        'aria-label="Retirer Brood"',
    ),
}


class PaneelLeveringenTaalTests(HerhalingTaalTestCase):
    def test_klaarstaand_en_extra_per_taal(self) -> None:
        order = _make_template_order(self.tenant, self.customer, self.product, self.locatie)
        ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=order, run_date=date(2026, 6, 1)
        )
        ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.product,
            quantity=1,
            created_by_actor=ActorType.CUSTOMER,
        )
        url = reverse("recurring-quickview", kwargs={"pk": self.schedule.pk})
        for taal, regels in LEVERINGEN.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in (
                    "Klaar voor de bakkerij",
                    "Eenmalig erbij",
                    "komt in de bestelling",
                    "Haal weg",
                ):
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)
