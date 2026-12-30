"""De tab Tijdlijn van de klantpagina in vier talen (BO06T031 en verder)."""

from __future__ import annotations

import datetime
import html
from decimal import Decimal

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone, translation

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin
from customers.models import Customer
from customers.services.customer_timeline import korte_datum
from customers.tests_language_hulp import KlantTaalTestCase
from notifications.models import EmailDeliveryLog
from orders.models import Order, OrderStatusLog
from products.models import Product, ProductRating

LEEG = {
    "nl": "Nog niets gebeurd met deze klant.",
    "en": "Nothing has happened with this customer yet.",
    "de": "Bei diesem Kunden ist noch nichts passiert.",
    "fr": "Il ne s’est encore rien passé avec ce client.",
}
GEFILTERD = {
    "nl": "Niets gevonden met dit filter.",
    "en": "Nothing found with this filter.",
    "de": "Mit diesem Filter wurde nichts gefunden.",
    "fr": "Rien trouvé avec ce filtre.",
}
# Misgegaan-pictogram, Beoordeling-pictogram en de verwijderknop in een beoordelingsrij.
BEOORDELING = {
    "nl": ('aria-label="Misgegaan"', 'aria-label="Beoordeling"', "Beoordeling verwijderen"),
    "en": ('aria-label="Failed"', 'aria-label="Review"', "Delete review"),
    "de": ('aria-label="Fehlgeschlagen"', 'aria-label="Bewertung"', "Bewertung löschen"),
    "fr": ('aria-label="Échec"', 'aria-label="Avis"', "Supprimer l’avis"),
}
PAGINERING = {
    "nl": ("Ouder", "Nieuwer"),
    "en": ("Older", "Newer"),
    "de": ("Ältere", "Neuere"),
    "fr": ("Plus anciens", "Plus récents"),
}
NIET_GEVONDEN = {
    "nl": "Deze beoordeling kon niet worden gevonden.",
    "en": "This review could not be found.",
    "de": "Diese Bewertung wurde nicht gefunden.",
    "fr": "Cet avis est introuvable.",
}
WEG = {
    "nl": "De beoordeling van Desembrood is weg.",
    "en": "The review of Desembrood has been removed.",
    "de": "Die Bewertung von Desembrood wurde entfernt.",
    "fr": "L’avis sur Desembrood a été supprimé.",
}


# (actie, nl, en, de, fr): de zin van een activiteit op de klant of zijn webshop-account.
ACTIES = [
    (
        "webshop_ingelogd_via_link",
        "Binnengekomen in de webshop via de link in een mail",
        "Entered the online shop via the link in an email",
        "Über den Link in einer E-Mail im Onlineshop angekommen",
        "Arrivé dans la boutique en ligne via le lien d’un e-mail",
    ),
    (
        "magic_link_aangevraagd",
        "Inloglink voor de webshop aangevraagd",
        "Login link for the online shop requested",
        "Anmeldelink für den Onlineshop angefordert",
        "Lien de connexion à la boutique en ligne demandé",
    ),
    (
        "customer_account_created",
        "Webshop-account aangemaakt",
        "Online shop account created",
        "Onlineshop-Konto angelegt",
        "Compte de la boutique en ligne créé",
    ),
    (
        "customer_account_activated",
        "Webshop-account geactiveerd",
        "Online shop account activated",
        "Onlineshop-Konto aktiviert",
        "Compte de la boutique en ligne activé",
    ),
    (
        "customer_account_deactivated",
        "Webshop-account gedeactiveerd",
        "Online shop account deactivated",
        "Onlineshop-Konto deaktiviert",
        "Compte de la boutique en ligne désactivé",
    ),
    ("customer_created", "Klant aangemaakt", "Customer created", "Kunde angelegt", "Client créé"),
    (
        "customer_edited",
        "Klantgegevens gewijzigd",
        "Customer details changed",
        "Kundendaten geändert",
        "Informations du client modifiées",
    ),
    (
        "customer_category_changed",
        "Klantgroep gewijzigd",
        "Customer group changed",
        "Kundengruppe geändert",
        "Groupe de clients modifié",
    ),
    (
        "customer_email_reactivated",
        "E-mailadres weer actief gezet",
        "Email address set to active again",
        "E-Mail-Adresse wieder aktiviert",
        "Adresse e-mail réactivée",
    ),
    (
        "customer_facturatie_mode_updated",
        "Facturatie-instelling gewijzigd",
        "Invoicing setting changed",
        "Rechnungseinstellung geändert",
        "Paramètre de facturation modifié",
    ),
    (
        "customer_deleted",
        "Klant verwijderd",
        "Customer deleted",
        "Kunde gelöscht",
        "Client supprimé",
    ),
    (
        "customer_archived",
        "Klant gearchiveerd",
        "Customer archived",
        "Kunde archiviert",
        "Client archivé",
    ),
    (
        "customer_unarchived",
        "Klant uit het archief gehaald",
        "Customer restored from the archive",
        "Kunde aus dem Archiv geholt",
        "Client sorti des archives",
    ),
    (
        "bestelherinnering_ingesteld",
        "Bestelherinnering ingesteld in de webshop",
        "Order reminder set in the online shop",
        "Bestellerinnerung im Onlineshop eingerichtet",
        "Rappel de commande défini dans la boutique en ligne",
    ),
    (
        "onbekende_proefactie",
        "Wijziging bij deze klant",
        "Change for this customer",
        "Änderung bei diesem Kunden",
        "Modification pour ce client",
    ),
]
# Korte koppen van de twee inlogacties, en de filterkeuze "Mails".
KOPPEN = {
    "nl": ("Binnen via link in mail", "Inloglink aangevraagd", "Mails"),
    "en": ("Entered via email link", "Login link requested", "Emails"),
    "de": ("Über E-Mail-Link gekommen", "Anmeldelink angefordert", "E-Mails"),
    "fr": ("Arrivé via un lien d’e-mail", "Lien de connexion demandé", "E-mails"),
}


class TijdlijnTaalBasis(KlantTaalTestCase):
    def maak_order(self, klant: Customer, nummer: str) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=klant,
            order_number=nummer,
            order_date=timezone.now(),
            total=Decimal("12.50"),
            fulfilment_type="pickup",
            pickup_date=timezone.localdate(),
        )

    def maak_beoordeling(self, klant: Customer, nummer: str, sterren: int) -> ProductRating:
        product, _ = Product.objects.get_or_create(
            tenant=self.tenant,
            sku="D1",
            defaults={"name": "Desembrood", "vat_category": self.vat_laag},
        )
        return ProductRating.objects.create(
            product=product,
            order=self.maak_order(klant, nummer),
            customer=klant,
            stars=sterren,
            feedback="Proeftekst",
        )


@override_settings(ALLOWED_HOSTS=["*"])
class TijdlijnVasteTekstenTests(TijdlijnTaalBasis):
    def test_lege_en_gefilterde_lijst_per_taal(self) -> None:
        klant = self.maak_klant()
        url = reverse("customers:timeline", args=[klant.pk])
        for taal in LEEG:
            leeg = self.pagina(taal, url)
            gefilterd = self.pagina(taal, url + "?soort=mails")
            with self.subTest(taal=taal):
                self.assertIn(LEEG[taal], leeg)
                self.assertIn(GEFILTERD[taal], gefilterd)
                if taal != "nl":
                    self.assertNotIn(LEEG["nl"], leeg)
                    self.assertNotIn(GEFILTERD["nl"], gefilterd)

    def test_beoordelingsrij_per_taal(self) -> None:
        klant = self.maak_klant()
        self.maak_beoordeling(klant, "KLT-1", 2)
        self.maak_beoordeling(klant, "KLT-2", 5)
        url = reverse("customers:timeline", args=[klant.pk])
        for taal in BEOORDELING:
            html = self.pagina(taal, url)
            for tekst in BEOORDELING[taal]:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)
            if taal != "nl":
                for tekst in BEOORDELING["nl"]:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)

    def test_paginering_per_taal(self) -> None:
        klant = self.maak_klant()
        for nummer in range(51):
            self.maak_order(klant, f"KLT-{nummer}")
        url = reverse("customers:timeline", args=[klant.pk])
        for taal in PAGINERING:
            ouder, nieuwer = PAGINERING[taal]
            eerste = self.pagina(taal, url)
            tweede = self.pagina(taal, url + "?pagina=2")
            with self.subTest(taal=taal):
                self.assertIn(f">{ouder}</button>", eerste)
                self.assertIn(f">{nieuwer}</button>", tweede)
                if taal != "nl":
                    self.assertNotIn(">Ouder</button>", eerste)
                    self.assertNotIn(">Nieuwer</button>", tweede)

    def test_beoordeling_verwijderen_meldingen_per_taal(self) -> None:
        klant = self.maak_klant()
        url = reverse("customers:beoordeling_verwijderen", args=[klant.pk])
        for taal in NIET_GEVONDEN:
            client = self.client_voor(taal)
            onbekend = client.post(url, data={"beoordeling_id": "999999"})
            rating = self.maak_beoordeling(klant, f"WEG-{taal}", 4)
            gelukt = client.post(url, data={"beoordeling_id": str(rating.pk)})
            with self.subTest(taal=taal):
                self.assertEqual(onbekend.status_code, 400)
                self.assertEqual(onbekend.json()["melding"], NIET_GEVONDEN[taal])
                self.assertEqual(gelukt.status_code, 200)
                self.assertEqual(gelukt.json()["melding"], WEG[taal])


@override_settings(ALLOWED_HOSTS=["*"])
class TijdlijnActiviteitTests(TijdlijnTaalBasis):
    def test_activiteiten_per_taal(self) -> None:
        klant = self.maak_klant()
        for actie, *_zinnen in ACTIES:
            ActivityLog.objects.create(
                tenant=self.tenant, action=actie, target_type="customer", target_id=klant.pk
            )
        url = reverse("customers:timeline", args=[klant.pk])
        for index, taal in enumerate(("nl", "en", "de", "fr"), start=1):
            html = self.pagina(taal, url)
            for rij in ACTIES:
                with self.subTest(taal=taal, actie=rij[0]):
                    self.assertIn(rij[index], html)
                    if taal != "nl" and rij[index] != rij[1]:
                        self.assertNotIn(f">{rij[1]}<", html)
            for tekst in KOPPEN[taal][:2]:
                with self.subTest(taal=taal, kop=tekst):
                    self.assertIn(tekst, html)
            if taal != "nl":
                for tekst in KOPPEN["nl"][:2]:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)

    def test_filterkeuzes_per_taal(self) -> None:
        klant = self.maak_klant()
        detail = reverse("customers:detail", args=[klant.pk])
        for taal in KOPPEN:
            html = self.pagina(taal, detail)
            with self.subTest(taal=taal):
                self.assertIn(f'<option value="mails">{KOPPEN[taal][2]}</option>', html)


WEEKDAGEN = {
    "nl": ("ma", "di", "wo", "do", "vr", "za", "zo"),
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
    "de": ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"),
    "fr": ("lun", "mar", "mer", "jeu", "ven", "sam", "dim"),
}
MAANDEN = {
    "nl": ("jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"),
    "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    "de": ("Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"),
    "fr": (
        "janv", "févr", "mars", "avr", "mai", "juin",
        "juil", "août", "sept", "oct", "nov", "déc",
    ),
}  # fmt: skip


class TijdlijnDatumTests(TijdlijnTaalBasis):
    def test_korte_datum_per_taal(self) -> None:
        jaar = timezone.localdate().year
        for taal in WEEKDAGEN:
            with translation.override(taal):
                for maand in range(1, 13):
                    dag = datetime.date(jaar, maand, 5)
                    verwacht = f"{WEEKDAGEN[taal][dag.weekday()]} 5 {MAANDEN[taal][maand - 1]}"
                    with self.subTest(taal=taal, dag=dag):
                        self.assertEqual(korte_datum(dag), verwacht)
                for dagnummer in range(1, 8):
                    dag = datetime.date(jaar, 10, dagnummer)
                    with self.subTest(taal=taal, dag=dag):
                        self.assertTrue(korte_datum(dag).startswith(WEEKDAGEN[taal][dag.weekday()]))

    def test_jaartal_bij_een_ander_jaar(self) -> None:
        dag = datetime.date(timezone.localdate().year - 1, 3, 2)
        for taal in WEEKDAGEN:
            with translation.override(taal):
                self.assertTrue(korte_datum(dag).endswith(f" {dag.year}"))


POGINGEN = {
    "nl": (
        "Bestelling geweigerd: de beveiligingscontrole lukte niet.",
        "Bestelling geweigerd: er was niet genoeg ruimte meer op die dag.",
        "Bestelling geweigerd: het gekozen tijdsblok was vol.",
        "Bestelling geweigerd: die dag kon niet meer.",
        "Bestelling geweigerd: de gegevens klopten niet.",
        "Bestelling geweigerd.",
        'Bestelling geweigerd met de melding "Proefmelding".',
        "In het mandje: 3 producten, afhalen do 8 okt. Samen ca. € 21,75.",
        "In het mandje: 1 product, bezorgen do 8 okt. Samen ca. € 10,00 excl. btw.",
        "In het mandje: 2 producten.",
        "1x Product dat niet meer bestaat",
        "Gisteren",
    ),
    "en": (
        "Order refused: the security check failed.",
        "Order refused: there was not enough capacity left on that day.",
        "Order refused: the chosen time slot was full.",
        "Order refused: that day was no longer possible.",
        "Order refused: the details were not correct.",
        "Order refused.",
        'Order refused with the message "Proefmelding".',
        "In the basket: 3 products, collection Thu 8 Oct. Total approx. €21.75.",
        "In the basket: 1 product, delivery Thu 8 Oct. Total approx. €10.00 excl. VAT.",
        "In the basket: 2 products.",
        "1x Product that no longer exists",
        "Yesterday",
    ),
    "de": (
        "Bestellung abgelehnt: Die Sicherheitsprüfung ist fehlgeschlagen.",
        "Bestellung abgelehnt: An diesem Tag war nicht mehr genug Platz.",
        "Bestellung abgelehnt: Der gewählte Zeitblock war voll.",
        "Bestellung abgelehnt: Dieser Tag war nicht mehr möglich.",
        "Bestellung abgelehnt: Die Angaben stimmten nicht.",
        "Bestellung abgelehnt.",
        "Bestellung abgelehnt mit der Meldung „Proefmelding“.",
        "Im Warenkorb: 3 Produkte, Abholung Do 8 Okt. Zusammen ca. 21,75 €.",
        "Im Warenkorb: 1 Produkt, Lieferung Do 8 Okt. Zusammen ca. 10,00 € zzgl. MwSt.",
        "Im Warenkorb: 2 Produkte.",
        "1x Produkt, das nicht mehr existiert",
        "Gestern",
    ),
    "fr": (
        "Commande refusée : le contrôle de sécurité a échoué.",
        "Commande refusée : il n’y avait plus assez de place ce jour-là.",
        "Commande refusée : le créneau choisi était complet.",
        "Commande refusée : ce jour n’était plus possible.",
        "Commande refusée : les informations étaient incorrectes.",
        "Commande refusée.",
        "Commande refusée avec le message « Proefmelding ».",
        "Dans le panier : 3 produits, retrait jeu 8 oct. Total environ 21,75 €.",
        "Dans le panier : 1 produit, livraison jeu 8 oct. Total environ 10,00 € hors TVA.",
        "Dans le panier : 2 produits.",
        "1x Produit qui n’existe plus",
        "Hier",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class TijdlijnPogingTests(FrozenTimeMixin, TijdlijnTaalBasis):
    FIXED_NOW = datetime.datetime(2026, 10, 6, 17, 30, 0)

    def _poging(self, klant: Customer, reden: str, **changes: object) -> None:
        ActivityLog.objects.create(
            tenant=self.tenant,
            action="bestelpoging_geweigerd",
            target_type="customer",
            target_id=klant.pk,
            changes={"reden": reden, **changes},
        )

    def test_pogingen_en_mandjes_per_taal(self) -> None:
        klant = self.maak_klant()
        product = Product.objects.create(
            tenant=self.tenant, name="Desembrood", sku="D1", vat_category=self.vat_laag
        )
        for reden in ("botcontrole", "capaciteit", "tijdslot_vol", "dag_niet_mogelijk"):
            self._poging(klant, reden)
        self._poging(klant, "validatie")
        self._poging(klant, "overig")
        self._poging(klant, "validatie", melding="Proefmelding.")
        self._poging(
            klant,
            "overig",
            fulfilment="pickup",
            datum="2026-10-08",
            bedrag="21.75",
            regels=[{"product_id": product.pk, "aantal": 3}],
        )
        self._poging(
            klant,
            "overig",
            fulfilment="delivery",
            datum="2026-10-08",
            bedrag="10.00",
            bedrag_incl_btw=False,
            regels=[{"product_id": product.pk, "aantal": 1}],
        )
        self._poging(klant, "overig", regels=[{"product_id": product.pk, "aantal": 2}])
        self._poging(klant, "overig", regels=[{"product_id": 999999, "aantal": 1}])
        gisteren = ActivityLog.objects.create(
            tenant=self.tenant,
            action="customer_created",
            target_type="customer",
            target_id=klant.pk,
        )
        ActivityLog.objects.filter(pk=gisteren.pk).update(
            created_at=timezone.now() - datetime.timedelta(days=1)
        )
        url = reverse("customers:timeline", args=[klant.pk])
        for taal in POGINGEN:
            tekst = html.unescape(self.pagina(taal, url))
            for regel in POGINGEN[taal]:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, tekst)
            if taal != "nl":
                for regel in POGINGEN["nl"]:
                    with self.subTest(taal=taal, nl=regel):
                        self.assertNotIn(regel, tekst)


# Per taal: het woord voor bestelling, de vijf herkomsten, afhalen, datum, bedrag, koppen en
# de zinnen van annuleren, mislukte betaling en beoordeling. Bedrag 1234,50 volgt de taal.
BESTELLINGEN = {
    "nl": {
        "order": "Bestelling",
        "heads": (
            "geplaatst in de webshop",
            "aangemaakt in de backoffice",
            "aangemaakt uit de vaste bestelling",
            "aangemaakt aan de kassa",
            "aangemaakt",
        ),
        "wijze": "afhalen",
        "datum": "do 8 okt",
        "bedrag": "€ 1.234,50",
        "extra": (
            "Besteld: T-1",
            "Bestelling C-1 geannuleerd",
            "Geannuleerd: C-1",
            "Betaling van bestelling F-1 mislukt; de bestelling staat niet",
            "Betaling mislukt: F-1",
            "Bekijk bestelling",
            "Desembrood beoordeeld met 4 van de 5 sterren.",
            "Beoordeling: 4 sterren, Desembrood",
            "Beoordeling: 1 ster, Desembrood",
        ),
    },
    "en": {
        "order": "Order",
        "heads": (
            "placed in the online shop",
            "created in the back office",
            "created from the recurring order",
            "created at the till",
            "created",
        ),
        "wijze": "collection",
        "datum": "Thu 8 Oct",
        "bedrag": "€1,234.50",
        "extra": (
            "Ordered: T-1",
            "Order C-1 cancelled",
            "Cancelled: C-1",
            "Payment for order F-1 failed; the order has not been placed",
            "Payment failed: F-1",
            "View order",
            "Desembrood rated 4 out of 5 stars.",
            "Review: 4 stars, Desembrood",
            "Review: 1 star, Desembrood",
        ),
    },
    "de": {
        "order": "Bestellung",
        "heads": (
            "im Onlineshop aufgegeben",
            "im Backoffice angelegt",
            "aus der wiederkehrenden Bestellung angelegt",
            "an der Kasse angelegt",
            "angelegt",
        ),
        "wijze": "Abholung",
        "datum": "Do 8 Okt",
        "bedrag": "1.234,50 €",
        "extra": (
            "Bestellt: T-1",
            "Bestellung C-1 storniert",
            "Storniert: C-1",
            "Die Zahlung für Bestellung F-1 ist fehlgeschlagen; die Bestellung ist nicht zustande gekommen",
            "Zahlung fehlgeschlagen: F-1",
            "Bestellung ansehen",
            "Desembrood mit 4 von 5 Sternen bewertet.",
            "Bewertung: 4 Sterne, Desembrood",
            "Bewertung: 1 Stern, Desembrood",
        ),
    },
    "fr": {
        "order": "Commande",
        "heads": (
            "passée dans la boutique en ligne",
            "créée dans le back-office",
            "créée à partir de la commande récurrente",
            "créée à la caisse",
            "créée",
        ),
        "wijze": "retrait",
        "datum": "jeu 8 oct",
        "bedrag": "1 234,50 €",
        "extra": (
            "Commandé : T-1",
            "Commande C-1 annulée",
            "Annulée : C-1",
            "Le paiement de la commande F-1 a échoué ; la commande n’a pas été enregistrée",
            "Échec du paiement : F-1",
            "Voir la commande",
            "Desembrood noté 4 sur 5 étoiles.",
            "Avis : 4 étoiles, Desembrood",
            "Avis : 1 étoile, Desembrood",
        ),
    },
}
HERKOMSTEN = ("webshop", "staff_backoffice", "recurring_cron", "kassa", "")


@override_settings(ALLOWED_HOSTS=["*"])
class TijdlijnBestellingTests(FrozenTimeMixin, TijdlijnTaalBasis):
    FIXED_NOW = datetime.datetime(2026, 10, 6, 17, 30, 0)

    def _order(self, klant: Customer, nummer: str, **extra: object) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=klant,
            order_number=nummer,
            order_date=timezone.now(),
            total=Decimal("1234.50"),
            **extra,
        )

    def test_bestellingen_statussen_en_beoordelingen_per_taal(self) -> None:
        klant = self.maak_klant()
        for index, herkomst in enumerate(HERKOMSTEN, start=1):
            self._order(
                klant, f"M-{index}", created_via=herkomst, fulfilment_type="pickup",
                pickup_date=datetime.date(2026, 10, 8),
            )  # fmt: skip
            self._order(klant, f"Z-{index}", created_via=herkomst)
        self._order(klant, "T-1", fulfilment_type="pickup", pickup_date=datetime.date(2026, 10, 8))
        for nummer, status in (("C-1", "cancelled"), ("F-1", "failed")):
            order = self._order(klant, nummer)
            OrderStatusLog.objects.create(
                order=order, old_status="pending", new_status=status, via="backoffice"
            )
        self.maak_beoordeling(klant, "R-1", 4)
        self.maak_beoordeling(klant, "R-2", 1)
        url = reverse("customers:timeline", args=[klant.pk])
        for taal, tekst in BESTELLINGEN.items():
            pagina = html.unescape(self.pagina(taal, url))
            verwacht = list(tekst["extra"])
            for index, kop in enumerate(tekst["heads"], start=1):
                bedrag = tekst["bedrag"]
                verwacht.append(
                    f"{tekst['order']} M-{index} {kop}, {tekst['wijze']} {tekst['datum']}, {bedrag}"
                )
                verwacht.append(f"{tekst['order']} Z-{index} {kop}, {bedrag}")
            for regel in verwacht:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, pagina)
            if taal != "nl":
                for regel in BESTELLINGEN["nl"]["extra"][:8]:
                    with self.subTest(taal=taal, nl=regel):
                        self.assertNotIn(regel, pagina)
                with self.subTest(taal=taal, nl="Bestelling M-1"):
                    self.assertNotIn("Bestelling M-1", pagina)


# (gebeurtenis, nl, en, de, fr) voor zin en kop van een mail; het label van het soort mail
# ("X onbekend" voor een onbekend soort) staat voorop.
MAILS = {
    "nl": (
        "X onbekend bezorgd",
        "X onbekend kwam niet aan: het adres weigerde de mail",
        "X onbekend kon tijdelijk niet worden afgeleverd",
        "X onbekend is door de klant als spam gemarkeerd",
        "X onbekend niet aangekomen",
        "X onbekend vertraagd",
        "X onbekend als spam gemeld",
    ),
    "en": (
        "X onbekend delivered",
        "X onbekend did not arrive: the address rejected the email",
        "X onbekend could not be delivered for now",
        "X onbekend was marked as spam by the customer",
        "X onbekend did not arrive",
        "X onbekend delayed",
        "X onbekend reported as spam",
    ),
    "de": (
        "X onbekend zugestellt",
        "X onbekend ist nicht angekommen: Die Adresse hat die E-Mail abgelehnt",
        "X onbekend konnte vorübergehend nicht zugestellt werden",
        "X onbekend wurde vom Kunden als Spam markiert",
        "X onbekend nicht angekommen",
        "X onbekend verzögert",
        "X onbekend als Spam gemeldet",
    ),
    "fr": (
        "X onbekend distribué",
        "X onbekend n’est pas arrivé : l’adresse a refusé l’e-mail",
        "X onbekend n’a pas pu être distribué temporairement",
        "X onbekend a été marqué comme spam par le client",
        "X onbekend non arrivé",
        "X onbekend retardé",
        "X onbekend signalé comme spam",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class TijdlijnMailTests(TijdlijnTaalBasis):
    def test_mailzinnen_per_taal(self) -> None:
        klant = self.maak_klant()
        for gebeurtenis in (
            EmailDeliveryLog.EventType.DELIVERED,
            EmailDeliveryLog.EventType.PERMANENT_FAIL,
            EmailDeliveryLog.EventType.TEMPORARY_FAIL,
            EmailDeliveryLog.EventType.COMPLAINED,
        ):
            EmailDeliveryLog.objects.create(
                tenant=self.tenant,
                event_type=gebeurtenis,
                recipient_email=klant.email,
                sender_domain="mail.example.com",
                email_type="x_onbekend",
            )
        url = reverse("customers:timeline", args=[klant.pk])
        for taal, zinnen in MAILS.items():
            pagina = self.pagina(taal, url)
            for zin in zinnen:
                with self.subTest(taal=taal, zin=zin):
                    self.assertIn(zin, pagina)
            if taal != "nl":
                for zin in MAILS["nl"]:
                    with self.subTest(taal=taal, nl=zin):
                        self.assertNotIn(zin, pagina)
