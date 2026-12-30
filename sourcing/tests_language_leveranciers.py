"""Leveranciers en hun profiel (BO16T030 e.v.) in vier talen."""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import translation

from core.models import TenantStaff
from core.test_base import AgendaEnBioAanMixin
from orders.tests_language_hulp import TALEN, BestellingTaalTestCase
from sourcing.models import Supplier
from sourcing.tests_language_hulp import controleer

LABELS: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Naam voor klanten</label>",
        ">Plaats</label>",
        ">Wie ze zijn</label>",
        ">Website of bron</label>",
        ">Foto</label>",
        ">Foto gemaakt door</label>",
        "> Toon dit profiel op de productpagina&#x27;s</label>",
        ">Wat</label>",
        ">Waarde</label>",
        ">Bron</label>",
        ">Volgorde</label>",
        'placeholder="Biologisch sinds"',
    ),
    "en": (
        ">Name for customers</label>",
        ">Town</label>",
        ">Who they are</label>",
        ">Website or source</label>",
        ">Photo</label>",
        ">Photo taken by</label>",
        "> Show this profile on the product pages</label>",
        ">What</label>",
        ">Value</label>",
        ">Source</label>",
        ">Order</label>",
        'placeholder="Organic since"',
    ),
    "de": (
        ">Name für Kundinnen und Kunden</label>",
        ">Ort</label>",
        ">Wer sie sind</label>",
        ">Website oder Quelle</label>",
        ">Foto</label>",
        ">Foto von</label>",
        "> Dieses Profil auf den Produktseiten anzeigen</label>",
        ">Was</label>",
        ">Wert</label>",
        ">Quelle</label>",
        ">Reihenfolge</label>",
        'placeholder="Bio seit"',
    ),
    "fr": (
        ">Nom pour les clients</label>",
        ">Ville</label>",
        ">Qui ils sont</label>",
        ">Site web ou source</label>",
        ">Photo</label>",
        ">Photo prise par</label>",
        "> Afficher ce profil sur les pages produit</label>",
        ">Quoi</label>",
        ">Valeur</label>",
        ">Source</label>",
        ">Ordre</label>",
        'placeholder="Bio depuis"',
    ),
}
OPGESLAGEN: dict[str, str] = {
    "nl": "Het profiel van Landgoud is opgeslagen.",
    "en": "The profile of Landgoud has been saved.",
    "de": "Das Profil von Landgoud wurde gespeichert.",
    "fr": "Le profil de Landgoud a été enregistré.",
}
FOTO_MAKER: dict[str, str] = {
    "nl": "Noem wie de foto maakte voor je hem openbaar toont.",
    "en": "Name who took the photo before you make it public.",
    "de": "Nenne, wer das Foto gemacht hat, bevor du es öffentlich zeigst.",
    "fr": "Indiquez qui a pris la photo avant de la rendre publique.",
}

LIJST = reverse("sourcing:leveranciers_page")

LIJST_TEKST: dict[str, tuple[str, ...]] = {
    "nl": (
        "<h1>Leveranciers</h1>",
        "Wie je meel, bonen en zaden teelt of maakt, zoals klanten het op de productpagina lezen.",
        ">Certificaten</a>",
        '<th scope="col">Leverancier</th>',
        '<th scope="col">Plaats</th>',
        '<th scope="col">Profiel</th>',
        '<span class="sr-only">Wijzigen</span>',
        ">Openbaar</span>",
        ">Niet openbaar</span>",
        ">Profiel wijzigen</a>",
    ),
    "en": (
        "<h1>Suppliers</h1>",
        "Who grows or makes your flour, beans and seeds, as customers read it on the product page.",
        ">Certificates</a>",
        '<th scope="col">Supplier</th>',
        '<th scope="col">Town</th>',
        '<th scope="col">Profile</th>',
        '<span class="sr-only">Edit</span>',
        ">Public</span>",
        ">Not public</span>",
        ">Edit profile</a>",
    ),
    "de": (
        "<h1>Lieferanten</h1>",
        "Wer dein Mehl, deine Bohnen und Samen anbaut oder herstellt, so wie Kundinnen und Kunden es auf der Produktseite lesen.",
        ">Zertifikate</a>",
        '<th scope="col">Lieferant</th>',
        '<th scope="col">Ort</th>',
        '<th scope="col">Profil</th>',
        '<span class="sr-only">Bearbeiten</span>',
        ">Öffentlich</span>",
        ">Nicht öffentlich</span>",
        ">Profil bearbeiten</a>",
    ),
    "fr": (
        "<h1>Fournisseurs</h1>",
        "Qui cultive ou fabrique votre farine, vos haricots et vos graines, tel que les clients le lisent sur la page produit.",
        ">Certificats</a>",
        '<th scope="col">Fournisseur</th>',
        '<th scope="col">Ville</th>',
        '<th scope="col">Profil</th>',
        '<span class="sr-only">Modifier</span>',
        ">Public</span>",
        ">Non public</span>",
        ">Modifier le profil</a>",
    ),
}
LEEG: dict[str, str] = {
    "nl": "Er zijn nog geen leveranciers. Ze komen erbij zodra je een levering of factuur invoert.",
    "en": "There are no suppliers yet. They are added as soon as you enter a delivery or an invoice.",
    "de": "Es gibt noch keine Lieferanten. Sie kommen dazu, sobald du einen Wareneingang oder eine Rechnung erfasst.",
    "fr": "Il n’y a pas encore de fournisseurs. Ils apparaissent dès que vous saisissez une réception ou une facture.",
}
PROFIEL_TEKST: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Terug naar leveranciers</a>",
        "Dit lezen klanten bij elk product van deze leverancier, zodra je het openbaar zet.",
        "<h2>Feiten</h2>",
        'Korte feiten met de bron erbij, bijvoorbeeld "Biologisch sinds" en "2002".',
        "> Weg</label>",
        ">Profiel opslaan</button>",
    ),
    "en": (
        ">Back to suppliers</a>",
        "This is what customers read on every product from this supplier, once you make it public.",
        "<h2>Facts</h2>",
        'Short facts with the source, for example "Organic since" and "2002".',
        "> Remove</label>",
        ">Save profile</button>",
    ),
    "de": (
        ">Zurück zu den Lieferanten</a>",
        "Das lesen Kundinnen und Kunden bei jedem Produkt dieses Lieferanten, sobald du es öffentlich machst.",
        "<h2>Fakten</h2>",
        "Kurze Fakten mit Quelle, zum Beispiel „Bio seit“ und „2002“.",
        "> Entfernen</label>",
        ">Profil speichern</button>",
    ),
    "fr": (
        ">Retour aux fournisseurs</a>",
        "Voici ce que les clients lisent sur chaque produit de ce fournisseur, dès que vous le rendez public.",
        "<h2>Faits</h2>",
        "Faits courts avec la source, par exemple « Bio depuis » et « 2002 ».",
        "> Retirer</label>",
        ">Enregistrer le profil</button>",
    ),
}


class LeveranciersTaalTests(AgendaEnBioAanMixin, BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(
            tenant=self.tenant, name="Landgoud", plaats="Tolbert", openbaar=True
        )
        Supplier.objects.create(tenant=self.tenant, name="Meneba")

    def test_lijst_in_vier_talen(self) -> None:
        for taal in TALEN:
            with self.subTest(taal=taal):
                html = self.pagina(taal, LIJST, rol=TenantStaff.ROLE_BAKER)
                controleer(self, taal, html, LIJST_TEKST)

    def test_lege_lijst_in_vier_talen(self) -> None:
        Supplier.objects.filter(tenant=self.tenant).delete()
        for taal in TALEN:
            with self.subTest(taal=taal):
                html = self.pagina(taal, LIJST, rol=TenantStaff.ROLE_BAKER)
                self.assertTrue(LEEG[taal] in html, taal)
                if taal != "nl":
                    self.assertFalse(LEEG["nl"] in html, taal)

    def test_profiel_in_vier_talen(self) -> None:
        url = reverse("sourcing:leveranciersprofiel_bewerken", args=[self.supplier.pk])
        for taal in TALEN:
            with self.subTest(taal=taal):
                html = self.pagina(taal, url, rol=TenantStaff.ROLE_BAKER)
                controleer(self, taal, html, PROFIEL_TEKST)
                controleer(self, taal, html, LABELS)

    def test_melding_na_opslaan_in_vier_talen(self) -> None:
        url = reverse("sourcing:leveranciersprofiel_bewerken", args=[self.supplier.pk])
        gegevens = {
            "plaats": "Tolbert",
            "feit-TOTAL_FORMS": "0",
            "feit-INITIAL_FORMS": "0",
            "feit-MIN_NUM_FORMS": "0",
            "feit-MAX_NUM_FORMS": "30",
        }
        for taal in TALEN:
            with self.subTest(taal=taal):
                response = self.client_voor(taal, TenantStaff.ROLE_BAKER).post(
                    url, gegevens, follow=True
                )
                self.assertTrue(OPGESLAGEN[taal] in response.content.decode(), taal)

    def test_foto_zonder_maker_in_vier_talen(self) -> None:
        self.supplier.foto.name = "leveranciers/x.jpg"
        for taal in TALEN:
            with self.subTest(taal=taal), translation.override(taal):
                with self.assertRaisesMessage(ValidationError, FOTO_MAKER[taal]):
                    self.supplier.clean()
