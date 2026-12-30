"""Bewerkbare regels en productkiezer van de wijzigpagina in vier talen (51T009)."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.test import override_settings

from accounts.models import CustomerAccount
from orders.models import OrderLine
from products.models import Product
from shop.tests_language_wijzigpagina import _WijzigBasis


@override_settings(ALLOWED_HOSTS=["*"])
class WijzigpaginaRegelsBewerkenTests(_WijzigBasis):
    def setUp(self) -> None:
        super().setUp()
        product = Product.objects.create(
            tenant=self.tenant, name="Pain aux céréales", is_active=True, vat_category=self.vat_laag
        )
        OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=2,
            unit_price=Decimal("4.50"),
            total_price=Decimal("9.00"),
            total_tax=Decimal("0.74"),
        )

    def test_regelblok_knoppen_en_contant_in_vier_talen(self) -> None:
        verwacht = {
            "nl": (
                "<span>Totaal</span>",
                "'Bij ophalen contant te voldoen: %(bedrag)s'.replace(",
                "is onder onze online-betaal-grens. Betaal direct in de winkel.",
                "het verschil reken je af bij Opslaan.",
                "<span>Stuur me een bevestigingsmail</span>",
                ">Bevestig wijzigingen<",
                'class="reorder-btn">Bestel opnieuw<',
            ),
            "en": (
                "<span>Total</span>",
                "'To pay in cash on collection: %(bedrag)s'.replace(",
                "below our minimum for online payment. Please pay in the shop.",
                "you settle the difference when you save.",
                "<span>Send me a confirmation email</span>",
                ">Confirm changes<",
                'class="reorder-btn">Order again<',
            ),
            "de": (
                "<span>Summe</span>",
                "'Bei Abholung bar zu zahlen: %(bedrag)s'.replace(",
                "Bitte zahle direkt im Laden.",
                "begleichst du beim Speichern.",
                "<span>Schick mir eine Bestätigungsmail</span>",
                ">Änderungen bestätigen<",
                'class="reorder-btn">Erneut bestellen<',
            ),
            "fr": (
                "<span>Total</span>",
                "'À régler en espèces au retrait : %(bedrag)s'.replace(",
                "Réglez-la directement en boutique.",
                "lors de l’enregistrement.",
                "<span>Envoyez-moi un e-mail de confirmation</span>",
                ">Confirmer les modifications<",
                'class="reorder-btn">Commander à nouveau<',
            ),
        }
        for taal, teksten in verwacht.items():
            with self.subTest(taal=taal):
                html = self.html(taal)
                for tekst in teksten:
                    self.assertIn(tekst, html)
                self.assertIn('x-text="datumTekst(currentPickupDate)"', html)
                self.assertNotIn("toLocaleDateString('nl-NL'", html)

    def test_productkiezer_in_vier_talen(self) -> None:
        verwacht = {
            "nl": (
                "+ Voeg toe uit assortiment<",
                'placeholder="Filter producten..."',
                ">Alles<",
                "Geen producten gevonden voor \\u0022%(zoek)s\\u0022.",
                ">Klaar<",
            ),
            "en": (
                "+ Add from products<",
                'placeholder="Filter products..."',
                ">All<",
                "No products found for \\u0022%(zoek)s\\u0022.",
                ">Done<",
            ),
            "de": (
                "+ Aus dem Sortiment hinzufügen<",
                'placeholder="Produkte filtern..."',
                ">Alle<",
                "Keine Produkte gefunden für „%(zoek)s“.",
                ">Fertig<",
            ),
            "fr": (
                "+ Ajouter depuis les produits<",
                'placeholder="Filtrer les produits..."',
                ">Tout<",
                "Aucun produit trouvé pour « %(zoek)s ».",
                ">Terminé<",
            ),
        }
        for taal, teksten in verwacht.items():
            with self.subTest(taal=taal):
                html = self.html(taal)
                for tekst in teksten:
                    self.assertIn(tekst, html)

    def test_zoekterm_staat_nooit_in_de_html(self) -> None:
        """De zoekterm gaat via x-text met een vervangfunctie: geen HTML en "$&" letterlijk."""
        html = self.html("en")
        self.assertIn(".replace('%(zoek)s', function () { return addSearch; })", html)
        self.assertIn(".replace('%(bedrag)s', function () { return euro(cashDue); })", html)
        self.assertNotIn('<span x-text="addSearch">', html)


@override_settings(ALLOWED_HOSTS=["*"])
class WijzigpaginaHerhaalmodalTests(_WijzigBasis):
    """De modal "Maak een vaste afspraak" op beide plekken van de wijzigpagina (51T010)."""

    VERWACHT = {
        "nl": (
            "Maak een vaste afspraak",
            ">Tweewekelijks<",
            ">Vaste dag vanaf<",
            ">Annuleren<",
            ">Stel afspraak in<",
            "['Ma','Di','Wo','Do','Vr','Za','Zo']",
        ),
        "en": (
            "Set up a recurring order",
            ">Every two weeks<",
            ">Starting on<",
            ">Cancel<",
            ">Set up<",
            "['Mo','Tu','We','Th','Fr','Sa','Su']",
        ),
        "de": (
            "Wiederkehrende Bestellung einrichten",
            ">Alle zwei Wochen<",
            ">Beginnt am<",
            ">Abbrechen<",
            ">Einrichten<",
            "['Mo','Di','Mi','Do','Fr','Sa','So']",
        ),
        "fr": (
            "Créer une commande récurrente",
            ">Toutes les deux semaines<",
            ">À partir du<",
            ">Annuler<",
            ">Valider<",
            "['Lu','Ma','Me','Je','Ve','Sa','Di']",
        ),
    }

    def setUp(self) -> None:
        super().setUp()
        CustomerAccount.objects.filter(user=self.klant).update(allows_on_account=True)

    def controleer(self) -> None:
        for taal, teksten in self.VERWACHT.items():
            with self.subTest(taal=taal):
                html = self.html(taal)
                for tekst in teksten:
                    self.assertIn(tekst, html)
                self.assertEqual(html.count('class="rec-weekday-chip"'), 1)

    def test_bewerkbaar(self) -> None:
        self.controleer()

    def test_afgerond(self) -> None:
        self.order.status = "delivered"
        self.order.save()
        self.controleer()


@override_settings(ALLOWED_HOSTS=["*"])
class WijzigpaginaBetaalkeuzeTests(_WijzigBasis):
    """Betaalkeuze in de herhaalmodal: include en kopie in de partial (51T011)."""

    VERWACHT = {
        "nl": (
            ">Op rekening<",
            ">Automatische incasso<",
            "Je betaalt de eerste",
        ),
        "en": (">On account<", ">Direct debit<", "You pay for the first order"),
        "de": (">Auf Rechnung<", ">Lastschrift<", "Die erste Bestellung bezahlst"),
        "fr": (">Sur facture<", ">Prélèvement automatique<", "Vous payez"),
    }

    def setUp(self) -> None:
        super().setUp()
        CustomerAccount.objects.filter(user=self.klant).update(allows_on_account=True)
        weigering = patch(
            "recurring_orders.services.mandate.direct_debit_refusal_reason", return_value=None
        )
        weigering.start()
        self.addCleanup(weigering.stop)

    def controleer(self) -> None:
        for taal, teksten in self.VERWACHT.items():
            with self.subTest(taal=taal):
                html = self.html(taal)
                for tekst in teksten:
                    self.assertIn(tekst, html)
                self.assertIn('<option value="direct_debit">', html)

    def test_bewerkbaar_via_de_include(self) -> None:
        self.controleer()

    def test_afgerond_via_de_partial(self) -> None:
        self.order.status = "delivered"
        self.order.save()
        self.controleer()
