"""Wijzigpagina van een bestelling in vier talen (tekstbatches 51T006 en verder)."""

from __future__ import annotations

import re
from datetime import date, time, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone, translation

from accounts.models import CustomerAccount
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product
from shop.tests_services_agenda import _AgendaBase
from shop.views.order_edit import _kort_dag


def _plat(html: str) -> str:
    html = " ".join(html.split())
    return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))


class _WijzigBasis(TwoTenantTestCase):
    """Ingelogde klant met een losse afhaalbestelling over een week."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        self.klant = User.objects.create_user(
            username="klant@example.com", email="klant@example.com", password="Zeer-Geheim-2026"
        )
        CustomerAccount.objects.create(user=self.klant, customer=self.customer, tenant=self.tenant)
        locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", address="Straat 1"
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("17.50"),
            pickup_date=timezone.localdate() + timedelta(days=7),
            pickup_location=locatie,
        )

    def html(self, language: str) -> str:
        self.customer.language_preference = language
        self.customer.save(update_fields=["language_preference"])
        client = Client()
        client.force_login(self.klant)
        response = client.get(
            f"/account/bestellingen/{self.order.pk}/wijzig/", HTTP_HOST=self.TENANT_DOMAIN
        )
        self.assertEqual(response.status_code, 200)
        return _plat(response.content.decode())

    def betaling_bezig(self) -> None:
        self.order.pending_payment_id = "tr_TEST_PENDING"
        self.order.pending_modification_data = {"lines": []}
        self.order.pending_modification_expires_at = timezone.now() + timedelta(minutes=15)
        self.order.save()


@override_settings(ALLOWED_HOSTS=["*"])
class WijzigpaginaKopTests(_WijzigBasis):
    def test_kop_navigatie_en_ordernummer_in_vier_talen(self) -> None:
        nummer = self.order.order_number
        verwacht = {
            "nl": (
                "Bestelling wijzigen - ",
                "Account navigatie",
                f"Bestelling #{nummer}",
                "Geplaatst op<strong>",
            ),
            "en": (
                "Change order - ",
                "Account navigation",
                f"Order #{nummer}",
                "Placed on<strong>",
            ),
            "de": (
                "Bestellung ändern - ",
                "Kontonavigation",
                f"Bestellung #{nummer}",
                "Aufgegeben am<strong>",
            ),
            "fr": (
                "Modifier la commande - ",
                "Navigation du compte",
                f"Commande #{nummer}",
                "Passée le<strong>",
            ),
        }
        for taal, teksten in verwacht.items():
            with self.subTest(taal=taal):
                html = self.html(taal)
                for tekst in teksten:
                    self.assertIn(tekst, html)
        self.assertNotIn("Bestelling wijzigen", self.html("en"))

    def test_betaling_bezig_in_vier_talen(self) -> None:
        self.betaling_bezig()
        verwacht = {
            "nl": (
                "Bezig met betaling, een ogenblik.",
                "Zodra de betaling rond is wordt je wijziging definitief.",
                "<strong>Pickup:</strong>",
            ),
            "en": (
                "Payment in progress, one moment.",
                "as soon as the payment is complete.",
                "<strong>Collection:</strong>",
            ),
            "de": (
                "Zahlung läuft, einen Moment.",
                "wird deine Änderung endgültig.",
                "<strong>Abholung:</strong>",
            ),
            "fr": (
                "Paiement en cours, un instant.",
                "dès que le paiement sera effectué.",
                "<strong>Retrait :</strong>",
            ),
        }
        for taal, teksten in verwacht.items():
            with self.subTest(taal=taal):
                html = self.html(taal)
                for tekst in teksten:
                    self.assertIn(tekst, html)
        self.assertNotIn("Bezig met betaling", self.html("fr"))


@override_settings(ALLOWED_HOSTS=["*"])
class WijzigpaginaAlleenLezenTests(_WijzigBasis):
    """Afgerond en voorbij de wijziggrens (51T007)."""

    def test_afgerond_geannuleerd_en_teruggeboekt_in_vier_talen(self) -> None:
        verwacht = {
            ("delivered", True): {
                "nl": "al opgehaald of afgerond. Bedankt!",
                "en": "This order was already collected or completed on<strong>",
                "de": "bereits abgeholt oder abgeschlossen. Danke!",
                "fr": "Cette commande a déjà été retirée ou finalisée le<strong>",
            },
            ("cancelled", False): {
                "nl": "Deze bestelling is geannuleerd.",
                "en": "This order has been cancelled.",
                "de": "Diese Bestellung wurde storniert.",
                "fr": "Cette commande a été annulée.",
            },
            ("refunded", False): {
                "nl": "Deze bestelling is teruggeboekt.",
                "en": "This order has been refunded.",
                "de": "Diese Bestellung wurde erstattet.",
                "fr": "Cette commande a été remboursée.",
            },
        }
        terug = {
            "nl": "Terug naar bestellingen",
            "en": "Back to orders",
            "de": "Zurück zu den Bestellungen",
            "fr": "Retour aux commandes",
        }
        for (status, met_dag), zinnen in verwacht.items():
            self.order.status = status
            if not met_dag:
                self.order.pickup_date = None
            self.order.save()
            for taal, zin in zinnen.items():
                with self.subTest(status=status, taal=taal):
                    html = self.html(taal)
                    self.assertIn(zin, html)
                    self.assertIn(terug[taal], html)

    def test_voorbij_de_grens_met_moment_in_de_paginataal(self) -> None:
        self.order.status = "processing"
        self.order.pickup_date = timezone.localdate() - timedelta(days=1)
        self.order.save()
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 1
        self.tenant.save()
        verwacht = {
            "nl": (
                "Wijzigen niet meer mogelijk.",
                "Wijzigen kon tot ",
                "Bel ons voor noodgevallen.",
                "<strong>Afhalen:</strong>",
            ),
            "en": (
                "Changes are no longer possible.",
                "Changes were possible until ",
                "give us a call.",
                "<strong>Collection:</strong>",
            ),
            "de": (
                "Änderungen sind nicht mehr möglich.",
                "Änderungen waren bis ",
                "dringenden Fällen an.",
                "<strong>Abholung:</strong>",
            ),
            "fr": (
                "Les modifications ne sont plus possibles.",
                "étaient possibles jusqu’au ",
                "appelez-nous.",
                "<strong>Retrait :</strong>",
            ),
        }
        for taal, teksten in verwacht.items():
            with self.subTest(taal=taal):
                html = self.html(taal)
                for tekst in teksten:
                    self.assertIn(tekst, html)
        self.assertRegex(self.html("en"), r"possible until [A-Z][a-z]{2} \d+ [A-Z][a-z]{2} 18:00\.")
        self.assertRegex(self.html("nl"), r"Wijzigen kon tot [a-z]{2} \d+ [a-z]{3} 18:00\.")


@override_settings(ALLOWED_HOSTS=["*"])
class WijzigpaginaRegelsEnAdresTests(_WijzigBasis):
    """Wat je hebt besteld, datum- en locatieblok, adresblok en cadeau (51T008)."""

    def setUp(self) -> None:
        super().setUp()
        product = Product.objects.create(
            tenant=self.tenant, name="Pain aux céréales", is_active=True, vat_category=self.vat_laag
        )
        OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=2,
            unit_price=Decimal("617.25"),
            total_price=Decimal("1234.50"),
            total_tax=Decimal("101.93"),
            custom_text="Hoera",
        )
        self.order.total = Decimal("1234.50")
        self.order.save()

    def test_wat_je_hebt_besteld_met_bedragen_per_taal(self) -> None:
        self.order.status = "delivered"
        self.order.save()
        verwacht = {
            "nl": (
                "Wat je hebt besteld",
                "Tekst:",
                "<strong>€ 1.234,50</strong>",
                "Bestel opnieuw",
            ),
            "en": ("What you ordered", "Text:", "<strong>€1,234.50</strong>", "Order again"),
            "de": (
                "Was du bestellt hast",
                "Text:",
                "<strong>1.234,50 €</strong>",
                "Erneut bestellen",
            ),
            "fr": (
                "Ce que vous avez commandé",
                "Texte :",
                "<strong>1 234,50 €</strong>",
                "Commander à nouveau",
            ),
        }
        for taal, teksten in verwacht.items():
            with self.subTest(taal=taal):
                html = self.html(taal)
                for tekst in teksten:
                    self.assertIn(tekst, html)

    def test_datum_en_locatieblok_in_vier_talen(self) -> None:
        verwacht = {
            "nl": ("Pickup-datum", "Pickup-locatie", ">Annuleer<", ">Ma<", ">vandaag<"),
            "en": ("Collection date", "Collection point", ">Cancel<", ">Mo<", ">today<"),
            "de": ("Abholdatum", "Abholort", ">Abbrechen<", ">Mo<", ">heute<"),
            "fr": ("Date de retrait", "Point de retrait", ">Annuler<", ">Lu<", ">aujourd’hui<"),
        }
        for taal, teksten in verwacht.items():
            with self.subTest(taal=taal):
                html = self.html(taal)
                for tekst in teksten:
                    self.assertIn(tekst, html)

    def test_adresblok_bij_bezorging_in_vier_talen(self) -> None:
        self.order.fulfilment_type = "delivery"
        self.order.pickup_date = None
        self.order.pickup_location = None
        self.order.delivery_date = timezone.localdate() + timedelta(days=7)
        self.order.save()
        verwacht = {
            "nl": ("Wordt bezorgd op", "Een ander adres? Pas het aan op je gegevens-pagina"),
            "en": ("Delivered to", "A different address? Change it on your details page"),
            "de": ("Wird geliefert an", "Eine andere Adresse? Ändere sie auf deiner Datenseite"),
            "fr": ("Livrée à", "Une autre adresse ? Modifiez-la sur votre page d’informations"),
        }
        for taal, teksten in verwacht.items():
            with self.subTest(taal=taal):
                html = self.html(taal)
                for tekst in teksten:
                    self.assertIn(tekst, html)

    def test_cadeaubestelling_met_vaste_producten(self) -> None:
        verwacht = {
            "nl": ("In deze bestelling zit een cadeau.", "€ 1.234,50"),
            "en": ("This order contains a gift", "€1,234.50"),
            "de": ("In dieser Bestellung ist ein Geschenk.", "1.234,50 €"),
            "fr": ("Cette commande contient un cadeau", "1 234,50 €"),
        }
        with patch("gifts.services.order_policy.order_has_gift", return_value=True):
            for taal, teksten in verwacht.items():
                with self.subTest(taal=taal):
                    html = self.html(taal)
                    for tekst in teksten:
                        self.assertIn(tekst, html)


@override_settings(ROOT_URLCONF="shop.urls")
class AlleenDezeDagTalenTests(_AgendaBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        klant = User.objects.create_user(username="banner-klant", password="pw")
        TenantStaff.objects.filter(user=klant).delete()
        CustomerAccount.objects.filter(customer=self.customer, tenant=self.tenant).update(
            user=klant, allows_on_account=True, is_active=True
        )
        self.browser = Client()
        self.browser.login(username="banner-klant", password="pw")

    def html(self, language: str) -> str:
        self.customer.language_preference = language
        self.customer.save(update_fields=["language_preference"])
        return _plat(
            self.browser.get(f"/account/bestellingen/{self.klaar.pk}/wijzig/").content.decode()
        )

    def test_banner_met_dag_in_de_paginataal(self) -> None:
        verwacht = {
            "nl": "Dit geldt alleen voor je bestelling van vr 8 mei.",
            "en": "This only applies to your order for Fri 8 May.",
            "de": "Das gilt nur für deine Bestellung vom Fr 8. Mai.",
            "fr": "Cela ne s’applique qu’à votre commande du ven 8 mai.",
        }
        link = {
            "nl": "Je vaste bestelling zelf wijzig je bij Je vaste bestelling.",
            "en": "go to Your recurring order.",
            "de": "unter Deine wiederkehrende Bestellung.",
            "fr": "allez dans Votre commande récurrente.",
        }
        for taal, zin in verwacht.items():
            with self.subTest(taal=taal):
                html = self.html(taal)
                self.assertIn(zin, html)
                self.assertIn(link[taal], html)

    def test_korte_dag_volgt_de_actieve_taal_en_nl_blijft(self) -> None:
        with translation.override("nl"):
            self.assertEqual(_kort_dag(self.klaar), "vr 8 mei")
        with translation.override("en"):
            self.assertEqual(_kort_dag(self.klaar), "Fri 8 May")
        self.assertEqual(self.klaar.pickup_date or self.klaar.delivery_date, date(2026, 5, 8))
