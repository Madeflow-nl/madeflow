"""Instellingen, tabbladen Juridisch en Beveiliging in vier talen (BO08T119 e.v.).

Alleen weergavetekst: de voorwaarden zelf (klanttekst), de 2FA-logica en de rechtencontroles zijn niet geraakt.
"""

from __future__ import annotations

import re
from html import unescape

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

JURIDISCH: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Algemene voorwaarden<",
        ">Privacyverklaring<",
        ">Cookiebeleid<",
        ">Paginatitel<",
        ">Inhoud<",
        ">Markdown wordt ondersteund<",
        ">Opslaan<",
        ">Annuleren<",
    ),
    "en": (
        ">Terms and conditions<",
        ">Privacy statement<",
        ">Cookie policy<",
        ">Page title<",
        ">Content<",
        ">Markdown is supported<",
        ">Save<",
        ">Cancel<",
    ),
    "de": (
        ">Allgemeine Geschäftsbedingungen<",
        ">Datenschutzerklärung<",
        ">Cookie-Richtlinie<",
        ">Seitentitel<",
        ">Inhalt<",
        ">Markdown wird unterstützt<",
        ">Speichern<",
        ">Abbrechen<",
    ),
    "fr": (
        ">Conditions générales<",
        ">Déclaration de confidentialité<",
        ">Politique en matière de cookies<",
        ">Titre de la page<",
        ">Contenu<",
        ">Markdown est pris en charge<",
        ">Enregistrer<",
        ">Annuler<",
    ),
}

BEVEILIGING: dict[str, tuple[str, ...]] = {
    "nl": (
        "<h2>Beveiliging</h2>",
        ">Tweestapsverificatie voor mijn team<",
        "Standaard aan, zo is je bakkerij beveiligd. Zet je dit uit, dan vervalt tweestapsverificatie voor je hele team, ook voor jou.",
        "Je zet tweestapsverificatie uit voor je hele team, ook voor jezelf. Een gestolen wachtwoord geeft dan directe toegang tot klantgegevens en geld-instellingen.",
        "Ja, ik begrijp het risico en wil het uitzetten.",
        ">Voor welke rollen is tweestapsverificatie verplicht?<",
        ">Kassa<",
        ">Medewerker<",
        ">Productie<",
        ">Eigenaar<",
        ">n.v.t. (pincode)<",
        'title="Waarom deze stand?"',
        ">Verplicht<",
        ">Niet verplicht<",
        ">Altijd verplicht<",
        ">aan zolang beveiliging aanstaat<",
        ">Uit = niet verplicht, maar de medewerker mag het later zelf aanzetten.<",
        "Waarom geen 2FA? De kassa logt in met een pincode op een vast toestel in de winkel",
        "Waarom nodig? Deze rol kan het hele klantenbestand inzien en bewerken",
        "Waarom nodig? Bovenop de klantgegevens beheert deze rol al je recepten en producten",
        "Waarom altijd verplicht? Dit account kan geld omleiden",
        'aria-label="Sluiten"',
        "on ? 'Aan' : 'Uit'",
    ),
    "en": (
        "<h2>Security</h2>",
        ">Two-step verification for my team<",
        "On by default, which keeps your bakery secure. If you turn this off, two-step verification no longer applies to your whole team, including you.",
        "You are turning off two-step verification for your whole team, including yourself. A stolen password then gives direct access to customer data and money settings.",
        "Yes, I understand the risk and want to turn it off.",
        ">For which roles is two-step verification mandatory?<",
        ">Cashier<",
        ">Staff member<",
        ">Production<",
        ">Owner<",
        ">n/a (PIN)<",
        'title="Why this setting?"',
        ">Required<",
        ">Not required<",
        ">Always required<",
        ">on as long as security is on<",
        ">Off = not required, but the staff member may turn it on themselves later.<",
        "Why no 2FA? The till logs in with a PIN on a fixed device in the shop",
        "Why is it needed? This role can view and edit the entire customer file",
        "Why is it needed? On top of the customer data, this role manages all your recipes and products",
        "Why always required? This account can redirect money",
        'aria-label="Close"',
        "on ? 'On' : 'Off'",
    ),
    "de": (
        "<h2>Sicherheit</h2>",
        ">Zweistufige Verifizierung für mein Team<",
        "Standardmäßig an, so ist deine Bäckerei geschützt. Schaltest du dies aus, entfällt die zweistufige Verifizierung für dein ganzes Team, auch für dich.",
        "Du schaltest die zweistufige Verifizierung für dein ganzes Team aus, auch für dich selbst. Ein gestohlenes Passwort gibt dann direkten Zugriff auf Kundendaten und Geldeinstellungen.",
        "Ja, ich verstehe das Risiko und möchte es ausschalten.",
        ">Für welche Rollen ist die zweistufige Verifizierung verpflichtend?<",
        ">Kassierer/in<",
        ">Mitarbeiter/in<",
        ">Produktion<",
        ">Inhaber/in<",
        ">entfällt (PIN)<",
        'title="Warum diese Einstellung?"',
        ">Verpflichtend<",
        ">Nicht verpflichtend<",
        ">Immer verpflichtend<",
        ">an, solange die Sicherheit aktiv ist<",
        ">Aus = nicht verpflichtend, aber der/die Mitarbeiter/in darf es später selbst einschalten.<",
        "Warum keine 2FA? Die Kasse meldet sich mit einer PIN an einem festen Gerät im Laden an",
        "Warum nötig? Diese Rolle kann den gesamten Kundenbestand einsehen und bearbeiten",
        "Warum nötig? Zusätzlich zu den Kundendaten verwaltet diese Rolle alle deine Rezepte und Produkte",
        "Warum immer verpflichtend? Dieses Konto kann Geld umleiten",
        'aria-label="Schließen"',
        "on ? 'Ein' : 'Aus'",
    ),
    "fr": (
        "<h2>Sécurité</h2>",
        ">Vérification en deux étapes pour mon équipe<",
        "Activée par défaut : votre boulangerie est ainsi protégée. Si vous la désactivez, la vérification en deux étapes ne s’applique plus à toute votre équipe, vous y compris.",
        "Vous désactivez la vérification en deux étapes pour toute votre équipe, vous compris. Un mot de passe volé donne alors un accès direct aux données clients et aux paramètres financiers.",
        "Oui, je comprends le risque et je veux la désactiver.",
        ">Pour quels rôles la vérification en deux étapes est-elle obligatoire ?<",
        ">Caissier(ère)<",
        ">Membre du personnel<",
        ">Production<",
        ">Propriétaire<",
        ">sans objet (code PIN)<",
        'title="Pourquoi ce réglage ?"',
        ">Obligatoire<",
        ">Non obligatoire<",
        ">Toujours obligatoire<",
        ">activée tant que la sécurité est activée<",
        ">Désactivé = non obligatoire, mais le membre du personnel peut l’activer lui-même plus tard.<",
        "Pourquoi pas de 2FA ? La caisse se connecte avec un code PIN sur un appareil fixe",
        "Pourquoi est-ce nécessaire ? Ce rôle peut consulter et modifier tout le fichier clients",
        "Pourquoi est-ce nécessaire ? En plus des données clients, ce rôle gère toutes vos recettes",
        "Pourquoi toujours obligatoire ? Ce compte peut détourner de l’argent",
        'aria-label="Fermer"',
        "on ? 'Activé' : 'Désactivé'",
    ),
}

MELDINGEN: dict[str, tuple[str, str]] = {
    "nl": (
        "Beveiligingsinstellingen opgeslagen.",
        "Je zet tweestapsverificatie voor het hele team uit. Bevestig dat je dat bewust doet; daarna is niemand beschermd, ook jij niet.",
    ),
    "en": (
        "Security settings saved.",
        "You are turning off two-step verification for the whole team. Confirm that you are doing this on purpose; after that nobody is protected, including you.",
    ),
    "de": (
        "Sicherheitseinstellungen gespeichert.",
        "Du schaltest die zweistufige Verifizierung für das ganze Team aus. Bestätige, dass du das bewusst tust; danach ist niemand geschützt, auch du nicht.",
    ),
    "fr": (
        "Paramètres de sécurité enregistrés.",
        "Vous désactivez la vérification en deux étapes pour toute l’équipe. Confirmez que vous le faites en connaissance de cause ; ensuite, personne n’est protégé, vous non plus.",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenBeveiligingTaalTests(BestellingTaalTestCase):
    @staticmethod
    def _toast(html: str) -> str:
        return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)

    def _url(self, tab: str) -> str:
        return reverse("core:settings_tab", kwargs={"tab": tab})

    def _html(self, taal: str, tab: str) -> str:
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, self._url(tab)), flags=re.S)
        return unescape(self._toast(re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html))))

    def _controleer(self, verwacht: dict[str, tuple[str, ...]], tab: str) -> None:
        alle_nl = set(verwacht["nl"])
        for taal, teksten in verwacht.items():
            html = self._html(taal, tab)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in alle_nl - set(teksten):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_juridisch(self) -> None:
        self._controleer(JURIDISCH, "juridisch")

    def test_juridische_teksten_blijven_zoals_ingevoerd(self) -> None:
        self.tenant.legal_terms_title = "Onze voorwaarden"
        self.tenant.legal_terms_content = "Artikel 1. Definities"
        self.tenant.save()
        for taal in ("nl", "en", "de", "fr"):
            html = self._html(taal, "juridisch")
            self.assertIn('value="Onze voorwaarden"', html, taal)
            self.assertIn("Artikel 1. Definities", html, taal)

    def test_beveiliging(self) -> None:
        self._controleer(BEVEILIGING, "beveiliging")

    def test_meldingen(self) -> None:
        for taal in ("nl", "en", "de", "fr"):
            opgeslagen, uitzetten = MELDINGEN[taal]
            client = self.client_voor(taal)
            url = self._url("beveiliging")
            html = unescape(
                self._toast(client.post(url, {"totp_active": "on"}, follow=True).content.decode())
            )
            self.assertIn(opgeslagen, html, taal)
            html = unescape(self._toast(client.post(url, {}, follow=True).content.decode()))
            self.assertIn(uitzetten, html, taal)
