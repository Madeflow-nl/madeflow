"""Instellingen, tabbladen Producten en Mededelingen in vier talen (BO08T052 e.v.).

Titels van mededelingen staan in de database en blijven zoals ingevoerd; de rest is vertaald.
"""

from __future__ import annotations

import re
from datetime import timedelta

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from announcements.models import Announcement
from orders.tests_language_hulp import BestellingTaalTestCase

TALEN = ("nl", "en", "de", "fr")

PRODUCTEN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Persoonlijke tekst op producten<",
        ">Standaard maximum aantal tekens<",
        "Per product overschrijfbaar in de productinstellingen. 1 tot 500.",
    ),
    "en": (
        ">Personal text on products<",
        ">Default maximum number of characters<",
        "Can be overridden per product in the product settings. 1 to 500.",
    ),
    "de": (
        ">Persönlicher Text auf Produkten<",
        ">Standardmäßige maximale Zeichenanzahl<",
        "Pro Produkt in den Produkteinstellungen überschreibbar. 1 bis 500.",
    ),
    "fr": (
        ">Texte personnalisé sur les produits<",
        ">Nombre maximal de caractères par défaut<",
        "Modifiable pour chaque produit dans ses réglages. 1 à 500.",
    ),
}

LIJST: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Mededelingen<",
        "Tijdelijke boodschap voor klanten, automatisch zichtbaar tussen start- en einddatum.",
        ">+ Nieuwe mededeling<",
        ">Blokkeert<",
        ">Kanalen<",
        ">Banner<",
        ">Bevestigingsmail<",
        ">Wijzigingsmail<",
        ">Klaar-mail<",
        ">Factuurmail<",
        ">Stil<",
        ">Uit zetten<",
        ">3 locaties<",
        ">Periode<",
        ">Locatie<",
        ">Bewerken<",
        ">Actief<",
    ),
    "en": (
        ">Announcements<",
        "Temporary message for customers, automatically visible between the start and end date.",
        ">+ New announcement<",
        ">Blocks orders<",
        ">Channels<",
        ">Banner<",
        ">Confirmation email<",
        ">Change email<",
        ">Ready-for-collection email<",
        ">Invoice email<",
        ">Silent<",
        ">Turn off<",
        ">3 locations<",
        ">Period<",
        ">Location<",
        ">Edit<",
        ">Active<",
    ),
    "de": (
        ">Mitteilungen<",
        "Vorübergehende Nachricht für Kunden, automatisch sichtbar zwischen Start- und Enddatum.",
        ">+ Neue Mitteilung<",
        ">Sperrt Bestellungen<",
        ">Kanäle<",
        ">Banner<",
        ">Bestätigungs-E-Mail<",
        ">Änderungs-E-Mail<",
        ">Abholbereit-E-Mail<",
        ">Rechnungs-E-Mail<",
        ">Still<",
        ">Ausschalten<",
        ">3 Standorte<",
        ">Zeitraum<",
        ">Standort<",
        ">Bearbeiten<",
        ">Aktiv<",
    ),
    "fr": (
        ">Annonces<",
        "Message temporaire pour les clients, automatiquement visible entre la date de début et la date de fin.",
        ">+ Nouvelle annonce<",
        ">Bloque les commandes<",
        ">Canaux<",
        ">Bannière<",
        ">E-mail de confirmation<",
        ">E-mail de modification<",
        ">E-mail de retrait prêt<",
        ">E-mail de facture<",
        ">Silencieux<",
        ">Désactiver<",
        ">3 lieux<",
        ">Période<",
        ">Lieu<",
        ">Modifier<",
        ">Active<",
    ),
}

LEEG: dict[str, tuple[str, str]] = {
    "nl": (
        "Nog geen mededelingen ingepland.",
        "Plan een korte boodschap en kies waar hij verschijnt.",
    ),
    "en": (
        "No announcements scheduled yet.",
        "Schedule a short message and choose where it appears.",
    ),
    "de": (
        "Noch keine Mitteilungen geplant.",
        "Plane eine kurze Nachricht und wähle, wo sie erscheint.",
    ),
    "fr": (
        "Aucune annonce planifiée pour l’instant.",
        "Planifiez un court message et choisissez où il s’affiche.",
    ),
}

BEVESTIG = {
    "nl": "Weet je zeker dat je",
    "en": "Are you sure you want to delete",
    "de": "Bist du sicher, dass du",
    "fr": "Voulez-vous vraiment supprimer",
}

MELDINGEN: dict[str, tuple[str, str, str]] = {
    "nl": (
        "Mededeling niet gevonden.",
        "Mededeling is nu inactief.",
        "Mededeling 'Sluiting' is verwijderd.",
    ),
    "en": (
        "Announcement not found.",
        "The announcement is now inactive.",
        "Announcement 'Sluiting' has been deleted.",
    ),
    "de": (
        "Mitteilung nicht gefunden.",
        "Die Mitteilung ist jetzt inaktiv.",
        "Mitteilung „Sluiting“ wurde gelöscht.",
    ),
    "fr": (
        "Annonce introuvable.",
        "L’annonce est maintenant inactive.",
        "L’annonce « Sluiting » a été supprimée.",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenMededelingenTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "mededelingen"})
        self.producten = reverse("core:settings_tab", kwargs={"tab": "producten"})

    @staticmethod
    def _toast(html: str) -> str:
        return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)

    def _html(self, taal: str, url: str) -> str:
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, url), flags=re.S)
        return re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html))

    def _mededeling(self, titel: str, kanalen: bool = True) -> Announcement:
        vandaag = timezone.localdate()
        return Announcement.objects.create(
            tenant=self.tenant,
            title=titel,
            body="Tekst",
            start_date=vandaag,
            end_date=vandaag + timedelta(days=3),
            show_on_website=kanalen,
            show_in_order_confirmation=kanalen,
            show_in_order_modified=kanalen,
            show_in_ready_for_pickup=kanalen,
            show_in_invoice=kanalen,
            blocks_orders=True,
        )

    def _vergelijk(self, taal: str, html: str, teksten: dict[str, tuple[str, ...]]) -> None:
        for tekst in teksten[taal]:
            self.assertIn(tekst, html, (taal, tekst))
        if taal != "nl":
            for nl in set(teksten["nl"]) - set(teksten[taal]):
                self.assertNotIn(nl, html, (taal, nl))

    def test_producten_per_taal(self) -> None:
        for taal in TALEN:
            self._vergelijk(taal, self._html(taal, self.producten), PRODUCTEN)

    def test_lijst_per_taal(self) -> None:
        from orders.models import PickupLocation

        mededeling = self._mededeling("Eigen titel")
        self._mededeling("Stille titel", kanalen=False)
        for naam in ("A", "B", "C"):
            mededeling.pickup_locations.add(
                PickupLocation.objects.create(tenant=self.tenant, name=naam)
            )
        for taal in TALEN:
            html = self._html(taal, self.url)
            self._vergelijk(taal, html, LIJST)
            self.assertIn("Eigen titel", html, taal)
            self.assertIn(f"confirm('{BEVESTIG[taal]}", self._toast(html), taal)
            # Kaarten, geen tabel: elke mededeling houdt bewerken, aan/uit en verwijderen (NL-19a).
            self.assertNotIn("<table", html, taal)
            self.assertEqual(html.count('class="med-rij'), 2, taal)
            self.assertIn(reverse("announcements:edit", kwargs={"pk": mededeling.pk}), html, taal)
            for actie in ("toggle", "delete"):
                self.assertEqual(html.count(f'name="action" value="{actie}"'), 2, (taal, actie))

    def test_kaart_toont_html_in_de_titel_als_tekst_en_verwijdert_alleen_met_post(self) -> None:
        mededeling = self._mededeling("<b>Vet</b> & <script>x()</script>")
        html = self._html("nl", self.url)
        self.assertIn("&lt;b&gt;Vet&lt;/b&gt; &amp; &lt;script&gt;", html)
        self.assertNotIn("<b>Vet</b>", html)
        self.assertNotIn("<script>x()", html)
        self.assertRegex(html, r'<form method="post"[^>]*onsubmit="return confirm\(')
        self.client_voor("nl").get(self.url, {"action": "delete", "pk": str(mededeling.pk)})
        self.assertTrue(Announcement.objects.filter(pk=mededeling.pk).exists())

    def test_verlopen_mededeling_is_gedimd_en_kan_niet_meer_aan_of_uit(self) -> None:
        mededeling = self._mededeling("Voorbij")
        vandaag = timezone.localdate()
        Announcement.objects.filter(pk=mededeling.pk).update(
            start_date=vandaag - timedelta(days=9), end_date=vandaag - timedelta(days=2)
        )
        html = self._html("nl", self.url)
        self.assertIn('class="med-rij st-opacity-6"', html)
        self.assertIn(">Verlopen<", html)
        self.assertNotIn('value="toggle"', html)
        self.assertIn('value="delete"', html)

    def test_leeg_per_taal(self) -> None:
        for taal in TALEN:
            html = self._html(taal, self.url)
            for tekst in LEEG[taal]:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in LEEG["nl"]:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_meldingen_per_taal(self) -> None:
        for taal in TALEN:
            client = self.client_voor(taal)
            antwoord = client.post(self.url, {"action": "toggle", "pk": "999999"}, follow=True)
            self.assertIn(MELDINGEN[taal][0], self._toast(antwoord.content.decode()), taal)
            mededeling = self._mededeling("Sluiting")
            antwoord = client.post(
                self.url, {"action": "toggle", "pk": str(mededeling.pk)}, follow=True
            )
            self.assertIn(MELDINGEN[taal][1], self._toast(antwoord.content.decode()), taal)
            antwoord = client.post(
                self.url, {"action": "delete", "pk": str(mededeling.pk)}, follow=True
            )
            self.assertIn(MELDINGEN[taal][2], self._toast(antwoord.content.decode()), taal)
