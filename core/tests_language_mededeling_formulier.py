"""Het formulier Nieuwe mededeling / Mededeling bewerken in vier talen (BO08T150 e.v.).

Bereikbaar vanaf Instellingen, tabblad Mededelingen. Alleen weergave: opslaan, kanalen en
sluitingen zijn niet geraakt.
"""

from __future__ import annotations

import re
from html import unescape

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from announcements.models import Announcement
from orders.tests_language_hulp import BestellingTaalTestCase

FORMULIER: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Nieuwe mededeling<",
        ">Instellingen<",
        ">Mededelingen<",
        ">Nieuw<",
        "Plan een korte boodschap die automatisch tussen start- en einddatum zichtbaar is op de gekozen kanalen.",
        ">Inhoud<",
        ">Titel<",
        "Maximaal 120 tekens. Wordt vetgedrukt boven het bericht getoond.",
        ">Bericht<",
        "Plat tekst en emoji. Regelafbrekingen blijven behouden.",
        ">Foto (optioneel)<",
        "Verschijnt boven de tekst in de mails, niet in de websitebanner. Maximaal 10 MB.",
        ">Periode<",
        ">Startdatum<",
        ">Einddatum<",
        "Telt mee tot 23:59.",
        ">Mededeling actief<",
        "Uit = gepauzeerd: de mededeling wordt niet getoond, ook niet binnen de looptijd.",
        ">Blokkeert bestellingen<",
        ">Klanten kunnen niet bestellen in deze periode<",
        "De dagen verdwijnen uit de afhaalkalender en herhaalorders worden overgeslagen.",
        ">Waar verschijnt de mededeling?<",
        "Selecteer minimaal een kanaal. Bij een blokkerende sluiting mag dit leeg blijven",
        ">Banner op website<",
        ">Bevestigingsmail<",
        ">Bestelling-aangepast-mail<",
        ">Klaar voor afhalen-mail<",
        ">Factuurmail<",
        ">Annuleren<",
        ">Opslaan<",
    ),
    "en": (
        ">New announcement<",
        ">Settings<",
        ">Announcements<",
        ">New<",
        "Schedule a short message that is automatically visible on the chosen channels between the start and end date.",
        ">Content<",
        ">Title<",
        "Maximum 120 characters. Shown in bold above the message.",
        ">Message<",
        "Plain text and emoji. Line breaks are kept.",
        ">Photo (optional)<",
        "Appears above the text in the emails, not in the website banner. Maximum 10 MB.",
        ">Period<",
        ">Start date<",
        ">End date<",
        "Included until 23:59.",
        ">Announcement active<",
        "Off = paused: the announcement is not shown, not even within its run period.",
        ">Blocks orders<",
        ">Customers cannot order during this period<",
        "The days disappear from the collection calendar and recurring orders are skipped.",
        ">Where does the announcement appear?<",
        "Select at least one channel. For a blocking closure this may stay empty",
        ">Banner on website<",
        ">Confirmation email<",
        ">Order-changed email<",
        ">Ready-for-collection email<",
        ">Invoice email<",
        ">Cancel<",
        ">Save<",
    ),
    "de": (
        ">Neue Mitteilung<",
        ">Einstellungen<",
        ">Mitteilungen<",
        ">Neu<",
        "Plane eine kurze Nachricht, die zwischen Start- und Enddatum automatisch auf den gewählten Kanälen sichtbar ist.",
        ">Inhalt<",
        ">Titel<",
        "Maximal 120 Zeichen. Wird fett über der Nachricht angezeigt.",
        ">Nachricht<",
        "Nur Text und Emojis. Zeilenumbrüche bleiben erhalten.",
        ">Foto (optional)<",
        "Erscheint in den E-Mails über dem Text, nicht im Website-Banner. Maximal 10 MB.",
        ">Zeitraum<",
        ">Startdatum<",
        ">Enddatum<",
        "Gilt bis 23:59 Uhr.",
        ">Mitteilung aktiv<",
        "Aus = pausiert: Die Mitteilung wird nicht angezeigt, auch nicht innerhalb des Zeitraums.",
        ">Blockiert Bestellungen<",
        ">Kunden können in diesem Zeitraum nicht bestellen<",
        "Die Tage verschwinden aus dem Abholkalender und wiederkehrende Bestellungen werden übersprungen.",
        ">Wo erscheint die Mitteilung?<",
        "Wähle mindestens einen Kanal aus. Bei einer blockierenden Schließung darf das leer bleiben",
        ">Banner auf der Website<",
        ">Bestätigungs-E-Mail<",
        ">E-Mail bei geänderter Bestellung<",
        ">E-Mail „Abholbereit“<",
        ">Rechnungs-E-Mail<",
        ">Abbrechen<",
        ">Speichern<",
    ),
    "fr": (
        ">Nouvelle annonce<",
        ">Paramètres<",
        ">Annonces<",
        ">Nouveau<",
        "Planifiez un court message qui s’affiche automatiquement sur les canaux choisis entre la date de début et la date de fin.",
        ">Contenu<",
        ">Titre<",
        "120 caractères maximum. Affiché en gras au-dessus du message.",
        ">Message<",
        "Texte brut et emoji. Les sauts de ligne sont conservés.",
        ">Photo (facultative)<",
        "Apparaît au-dessus du texte dans les e-mails, pas dans la bannière du site web. 10 Mo maximum.",
        ">Période<",
        ">Date de début<",
        ">Date de fin<",
        "Valable jusqu’à 23:59.",
        ">Annonce active<",
        "Désactivée = en pause : l’annonce n’est pas affichée, même pendant sa période.",
        ">Bloque les commandes<",
        ">Les clients ne peuvent pas commander pendant cette période<",
        "Les jours disparaissent du calendrier de retrait et les commandes récurrentes sont ignorées.",
        ">Où l’annonce apparaît-elle ?<",
        "Sélectionnez au moins un canal. Pour une fermeture bloquante, cela peut rester vide",
        ">Bannière sur le site web<",
        ">E-mail de confirmation<",
        ">E-mail de commande modifiée<",
        ">E-mail « commande prête »<",
        ">E-mail de facture<",
        ">Annuler<",
        ">Enregistrer<",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class MededelingFormulierTaalTests(BestellingTaalTestCase):
    def _html(self, taal: str, url: str) -> str:
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, url), flags=re.S)
        return unescape(re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html)))

    def test_nieuw(self) -> None:
        url = reverse("announcements:create")
        alle_nl = set(FORMULIER["nl"])
        gedeeld = {">Titel<", ">Message<", ">Nouveau<"}
        for taal, teksten in FORMULIER.items():
            html = self._html(taal, url)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in alle_nl - set(teksten) - gedeeld:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_bewerken_en_meldingen(self) -> None:
        vandaag = timezone.localdate()
        mededeling = Announcement.objects.create(
            tenant=self.tenant,
            title="Proef",
            body="x",
            start_date=vandaag,
            end_date=vandaag,
            show_on_website=True,
        )
        url = reverse("announcements:edit", kwargs={"pk": mededeling.pk})
        titels = {
            "nl": ">Mededeling bewerken<",
            "en": ">Edit announcement<",
            "de": ">Mitteilung bearbeiten<",
            "fr": ">Modifier l’annonce<",
        }
        opgeslagen = {
            "nl": "Mededeling 'Proef' is bijgewerkt.",
            "en": "Announcement 'Proef' updated.",
            "de": "Mitteilung 'Proef' aktualisiert.",
            "fr": "Annonce 'Proef' mise à jour.",
        }
        for taal, titel in titels.items():
            self.assertIn(titel, self._html(taal, url), taal)
            antwoord = self.client_voor(taal).post(
                url,
                {
                    "title": "Proef",
                    "body": "x",
                    "start_date": vandaag.isoformat(),
                    "end_date": vandaag.isoformat(),
                    "show_on_website": "on",
                    "is_active": "on",
                },
                follow=True,
            )
            html = unescape(
                re.sub(
                    r"\\u([0-9A-Fa-f]{4})",
                    lambda m: chr(int(m.group(1), 16)),
                    antwoord.content.decode(),
                )
            )
            self.assertIn(opgeslagen[taal], html, taal)
