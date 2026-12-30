"""Dag afsluiten in vier talen (BO02T023 e.v.)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.utils import timezone

from core.test_base import FrozenTimeMixin
from kassa.services.tafelplan import open_table, save_floor_plan
from kassa.tests_language_kastelling import TaalPaginaTests
from orders.models import Order
from orders.models.order_line import OrderLine
from products.models import Product, ProductPrice

# Dag afsluiten (kassa).
DAG = {
    "nl": [
        "<title>Dagafsluiten - ",
        "&larr; Terug naar profiel",
        'k-dag-title">Dagafsluiten</h1>',
        "Vul per product in hoeveel er aan het eind van de dag over was.",
        "Vergeten? Je kunt tot 7 dagen terug.",
        'aria-label="Dag eerder"',
        'aria-label="Dag om af te sluiten"',
        'k-dag-datum-btn">Toon</button>',
        'aria-label="Minder"',
        'aria-label="Over van Volkoren"',
        'aria-label="Meer"',
        "Deze dag was een uitschieter (niet meeleren in de voorspelling)",
        'k-pin-submit">Opslaan</button>',
    ],
    "en": [
        "<title>Close the day - ",
        "&larr; Back to profile",
        'k-dag-title">Close the day</h1>',
        "Enter for each product how many were left at the end of the day.",
        "Forgot? You can go back up to 7 days.",
        'aria-label="Previous day"',
        'aria-label="Day to close"',
        'k-dag-datum-btn">Show</button>',
        'aria-label="Fewer"',
        'aria-label="Left over: Volkoren"',
        'aria-label="More"',
        "This day was an outlier (do not learn from it in the forecast)",
        'k-pin-submit">Save</button>',
    ],
    "de": [
        "<title>Tagesabschluss - ",
        "&larr; Zurück zum Profil",
        'k-dag-title">Tagesabschluss</h1>',
        "Trage für jedes Produkt ein, wie viel am Ende des Tages übrig war.",
        "Vergessen? Du kannst bis zu 7 Tage zurückgehen.",
        'aria-label="Vortag"',
        'aria-label="Abzuschließender Tag"',
        'k-dag-datum-btn">Anzeigen</button>',
        'aria-label="Weniger"',
        'aria-label="Übrig: Volkoren"',
        'aria-label="Mehr"',
        "Dieser Tag war ein Ausreißer (nicht in die Prognose einfließen lassen)",
        'k-pin-submit">Speichern</button>',
    ],
    "fr": [
        "<title>Clôturer la journée - ",
        "&larr; Retour au profil",
        'k-dag-title">Clôturer la journée</h1>',
        "Indiquez pour chaque produit ce qui restait à la fin de la journée.",
        "Oublié ? Vous pouvez remonter jusqu’à 7 jours.",
        'aria-label="Jour précédent"',
        'aria-label="Journée à clôturer"',
        'k-dag-datum-btn">Afficher</button>',
        'aria-label="Moins"',
        'aria-label="Reste : Volkoren"',
        'aria-label="Plus"',
        "Cette journée était exceptionnelle (ne pas l’intégrer à la prévision)",
        'k-pin-submit">Enregistrer</button>',
    ],
}
DAG_LEEG = {
    "nl": ["Er zijn vandaag nog geen producten om af te sluiten."],
    "en": ["There are no products to close yet today."],
    "de": ["Heute gibt es noch keine Produkte zum Abschließen."],
    "fr": ["Il n’y a pas encore de produits à clôturer aujourd’hui."],
}
DAG_TERUG = {
    "nl": [
        "Je vult <strong>dinsdag 5 mei</strong> in, niet vandaag.",
        ">Terug naar vandaag</a>",
        "Er zijn op dinsdag 5 mei geen producten om af te sluiten.",
    ],
    "en": [
        "You are filling in <strong>Tuesday 5 May</strong>, not today.",
        ">Back to today</a>",
        "There are no products to close on Tuesday 5 May.",
    ],
    "de": [
        "Du trägst <strong>Dienstag 5 Mai</strong> ein, nicht heute.",
        ">Zurück zu heute</a>",
        "Am Dienstag 5 Mai gibt es keine Produkte zum Abschließen.",
    ],
    "fr": [
        "Vous saisissez <strong>mardi 5 mai</strong>, pas aujourd’hui.",
        ">Retour à aujourd’hui</a>",
        "Il n’y a pas de produits à clôturer le mardi 5 mai.",
    ],
}
DAG_TAFEL = {
    "nl": [
        "Er staan nog 1 tafel open.",
        "Reken ze af in de zaal voor je de dag afsluit.",
        "Terras 3: € 5.46 (0 min stil)",
    ],
    "en": [
        "1 table is still open.",
        "Settle them in the room before you close the day.",
        "Terras 3: € 5.46 (0 min idle)",
    ],
    "de": [
        "Es ist noch 1 Tisch offen.",
        "Rechne sie im Gastraum ab, bevor du den Tag abschließt.",
        "Terras 3: € 5.46 (0 Min. ohne Aktivität)",
    ],
    "fr": [
        "1 table est encore ouverte.",
        "Encaissez-les dans la salle avant de clôturer la journée.",
        "Terras 3 : € 5.46 (0 min d’inactivité)",
    ],
}
DAG_OPGESLAGEN = {
    "nl": "Dagafsluiten opgeslagen.",
    "en": "End-of-day closing saved.",
    "de": "Tagesabschluss gespeichert.",
    "fr": "Clôture de la journée enregistrée.",
}
DAG_ONGELDIG = {
    "nl": [
        "Ongeldige datum.",
        "Je kunt geen dag in de toekomst afsluiten.",
        "Je kunt tot 7 dagen terug afsluiten.",
    ],
    "en": [
        "Invalid date.",
        "You cannot close a day in the future.",
        "You can close a day up to 7 days back.",
    ],
    "de": [
        "Ungültiges Datum.",
        "Du kannst keinen Tag in der Zukunft abschließen.",
        "Du kannst bis zu 7 Tage rückwirkend abschließen.",
    ],
    "fr": [
        "Date invalide.",
        "Vous ne pouvez pas clôturer une journée future.",
        "Vous pouvez clôturer une journée jusqu’à 7 jours en arrière.",
    ],
}
DAG_VELDFOUT = {
    "nl": ["Kan niet negatief zijn.", "Vul een heel getal in."],
    "en": ["Cannot be negative.", "Enter a whole number."],
    "de": ["Darf nicht negativ sein.", "Gib eine ganze Zahl ein."],
    "fr": ["Ne peut pas être négatif.", "Saisissez un nombre entier."],
}


class DagafsluitenLanguageTests(FrozenTimeMixin, TaalPaginaTests):
    """/dagafsluiten/ in vier talen; 'vandaag' staat vast op woensdag 6 mei 2026."""

    def verkoop_vandaag(self) -> Product:
        brood = Product.objects.create(tenant=self.tenant, name="Volkoren", webshop_order=0)
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            production_date=date(2026, 5, 6),
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=brood,
            quantity=3,
            unit_price=Decimal("1.000000"),
            unit_price_incl=Decimal("1.09"),
            total_price=Decimal("1.00"),
            total_tax=Decimal("0.09"),
        )
        return brood

    def test_dagafsluiten_in_vier_talen(self) -> None:
        self.verkoop_vandaag()
        self.controleer(DAG, "/dagafsluiten/")

    def test_dagafsluiten_zonder_producten_in_vier_talen(self) -> None:
        self.controleer(DAG_LEEG, "/dagafsluiten/")

    def test_dagafsluiten_een_dag_terug_in_vier_talen(self) -> None:
        self.controleer(DAG_TERUG, "/dagafsluiten/?datum=2026-05-05")

    def test_dagafsluiten_open_tafel_in_vier_talen(self) -> None:
        brood = self.verkoop_vandaag()
        [tafel] = save_floor_plan(
            tenant=self.tenant,
            actor=User.objects.create_user(username="opener", password="x"),  # noqa: S106
            tafels=[
                {
                    "naam": "Terras 3",
                    "pos_x": 200,
                    "pos_y": 200,
                    "shape": "rond",
                    "seats": 2,
                    "size_x": 110,
                    "size_y": 110,
                }
            ],
        )
        brood.vat_category = self.vat_laag
        brood.save(update_fields=["vat_category"])
        ProductPrice.objects.create(
            product=brood, category=self.price_category, price=Decimal("2.50")
        )
        open_table(
            tenant=self.tenant,
            actor=User.objects.get(username="opener"),
            table_id=tafel.pk,
            lines=[{"product_id": brood.pk, "quantity": 2}],
        )
        self.controleer(DAG_TAFEL, "/dagafsluiten/")

    def test_dagafsluiten_opgeslagen_in_vier_talen(self) -> None:
        brood = self.verkoop_vandaag()
        for taal, tekst in DAG_OPGESLAGEN.items():
            html = self.pagina(taal, "/dagafsluiten/", data={f"over_{brood.pk}": "2"})
            with self.subTest(taal=taal):
                self.assertIn(tekst, html)

    def test_dagafsluiten_ongeldige_dag_in_vier_talen(self) -> None:
        for taal, teksten in DAG_ONGELDIG.items():
            for datum, tekst in zip(("x", "2026-05-07", "2026-04-01"), teksten, strict=True):
                html = self.pagina(taal, "/dagafsluiten/", data={"datum": datum})
                with self.subTest(taal=taal, datum=datum):
                    self.assertIn(tekst, html)

    def test_dagafsluiten_veldfouten_in_vier_talen(self) -> None:
        brood = self.verkoop_vandaag()
        for taal, teksten in DAG_VELDFOUT.items():
            for waarde, tekst in zip(("-1", "x"), teksten, strict=True):
                html = self.pagina(taal, "/dagafsluiten/", data={f"over_{brood.pk}": waarde})
                with self.subTest(taal=taal, waarde=waarde):
                    self.assertIn(tekst, html)
