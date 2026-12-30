"""Detailpagina van een bestelling in vier talen (BO04T026 e.v.)."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from orders.models import OrderStatusLog
from orders.tests_language_hulp import BestellingTaalTestCase

KOP = {
    "nl": ("Bestelling", "Communicatie", "Overzicht"),
    "en": ("Order", "Communication", "Overview"),
    "de": ("Bestellung", "Kommunikation", "Übersicht"),
    "fr": ("Commande", "Communication", "Aperçu"),
}


@override_settings(ALLOWED_HOSTS=["*"])
class DetailKopTaalTests(BestellingTaalTestCase):
    def test_kop_en_tabs_per_taal(self) -> None:
        order = self.maak_bestelling(order_number="1234")
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        for taal, (kop, communicatie, overzicht) in KOP.items():
            html = self.pagina(taal, url)
            with self.subTest(taal=taal):
                self.assertIn(f"<title>{kop} #1234 -", html.replace("<title> ", "<title>"))
                self.assertIn(f">{communicatie}</button>", html)
                self.assertIn(f">{overzicht}</button>", html)
                if taal != "nl":
                    self.assertNotIn(">Communicatie</button>", html)

    def test_annuleringsnotitie_per_taal(self) -> None:
        order = self.maak_bestelling(
            status="refunded", refunded_at=timezone.now(), cancellation_reason="Proef"
        )
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        verwacht = {
            "nl": "Refund uitgevoerd op",
            "en": "Refund issued on",
            "de": "Rückerstattung durchgeführt am",
            "fr": "Remboursement effectué le",
        }
        for taal, tekst in verwacht.items():
            html = self.pagina(taal, url)
            with self.subTest(taal=taal):
                self.assertIn(tekst, html)
                if taal != "nl":
                    self.assertNotIn("Refund uitgevoerd op", html)

    def test_kindbanner_per_taal(self) -> None:
        moeder = self.maak_bestelling(order_number="900")
        kind = self.maak_bestelling(order_number="901", split_parent=moeder)
        url = reverse("orders:detail", kwargs={"order_id": kind.pk})
        verwacht = {
            "nl": "Bekijk moeder-bestelling",
            "en": "View parent order",
            "de": "Zur übergeordneten Bestellung",
            "fr": "Voir la commande d’origine",
        }
        for taal, tekst in verwacht.items():
            html = self.pagina(taal, url)
            with self.subTest(taal=taal):
                self.assertIn(tekst, html)
                if taal != "nl":
                    self.assertNotIn("Bekijk moeder-bestelling", html)


WERKBALK = {
    "nl": ("Wijzigingen opslaan", "Andere status…", "Pakbon (PDF)", "Maak een vaste afspraak"),
    "en": ("Save changes", "Other status…", "Packing slip (PDF)", "Set up a recurring order"),
    "de": (
        "Änderungen speichern",
        "Anderer Status…",
        "Lieferschein (PDF)",
        "Wiederkehrende Bestellung einrichten",
    ),
    "fr": (
        "Enregistrer les modifications",
        "Autre statut…",
        "Bon de livraison (PDF)",
        "Créer une commande récurrente",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class DetailWerkbalkTaalTests(BestellingTaalTestCase):
    def test_werkbalk_en_vaste_afspraak_per_taal(self) -> None:
        order = self.maak_bestelling(order_number="1235", fulfilment_type="delivery")
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        for taal, regels in WERKBALK.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                with self.subTest(taal=taal, nl=True):
                    self.assertNotIn("Wijzigingen opslaan", html)
                    self.assertNotIn(">Andere status…<", html)

    def test_annuleren_heet_stornieren_in_het_duits(self) -> None:
        order = self.maak_bestelling(order_number="1236")
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        self.assertIn("Stornieren", self.pagina("de", url))
        self.assertNotIn("Stornieren", self.pagina("en", url))


STATUSTRACK = {
    "nl": ("Klaarzetten voor afhaal", "tik om door te zetten"),
    "en": ("Prepare for collection", "tap to advance"),
    "de": ("Zur Abholung bereitstellen", "zum Weiterschalten tippen"),
    "fr": ("Préparer pour le retrait", "touchez pour passer à l’étape suivante"),
}
HISTORIE = {
    "nl": (
        "Statushistorie",
        "Wijzigingshistorie",
        "automatisch (betaling)",
        "Nog geen wijzigingen.",
    ),
    "en": ("Status history", "Change history", "automatic (payment)", "No changes yet."),
    "de": ("Statusverlauf", "Änderungsverlauf", "automatisch (Zahlung)", "Noch keine Änderungen."),
    "fr": (
        "Historique des statuts",
        "Historique des modifications",
        "automatique (paiement)",
        "Aucune modification pour l’instant.",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class DetailStatusEnLogsTaalTests(BestellingTaalTestCase):
    def test_statustrack_per_taal(self) -> None:
        order = self.maak_bestelling(order_number="1237")
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        for taal, (actie, hint) in STATUSTRACK.items():
            html = self.pagina(taal, url)
            with self.subTest(taal=taal):
                self.assertIn(actie, html)
                self.assertIn(hint, html)
                if taal != "nl":
                    self.assertNotIn("tik om door te zetten", html)

    def test_historie_per_taal(self) -> None:
        order = self.maak_bestelling(order_number="1238")
        OrderStatusLog.objects.create(
            order=order, old_status="pending", new_status="processing", via="webhook"
        )
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        for taal, regels in HISTORIE.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                self.assertNotIn("automatisch (betaling)", html)
