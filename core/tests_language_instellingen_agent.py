"""Instellingen, tab Koppelingen: kaart Agent-toegang en log van de AI-assistenten in vier talen (BO14T004 e.v.).

De naam van een sleutel is invoer van de bakker en blijft zoals ingevoerd.
"""

from __future__ import annotations

import re
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone, translation

from api.models import AgentCallLog, AgentToken
from api.services.agent_token import geef_uit, trek_in, zet_ingang
from core.models import Tenant, TenantStaff
from orders.tests_language_hulp import BestellingTaalTestCase

URL = reverse("core:settings_tab", kwargs={"tab": "koppelingen"})

# Kaart met schakelaar uit (platform aan): kop, uitleg en schakelaar.
UIT: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Agent-toegang (MCP)<",
        ">Uit<",
        "Laat een AI-assistent, zoals Claude, je bestellingen lezen",
        "Elke wijziging moet je eerst zelf bevestigen.",
        ">Agent-toegang aanzetten<",
    ),
    "en": (
        ">Agent access (MCP)<",
        ">Off<",
        "Let an AI assistant, such as Claude, read your orders",
        "You always have to confirm every change yourself first.",
        ">Turn on agent access<",
    ),
    "de": (
        ">Agentenzugriff (MCP)<",
        ">Aus<",
        "Lass einen KI-Assistenten wie Claude deine Bestellungen lesen",
        "Jede Änderung musst du zuerst selbst bestätigen.",
        ">Agentenzugriff einschalten<",
    ),
    "fr": (
        ">Accès agent (MCP)<",
        ">Désactivé<",
        "Laissez un assistant IA, comme Claude, lire vos commandes",
        "Vous devez d’abord confirmer vous-même chaque modification.",
        ">Activer l’accès agent<",
    ),
}
# Schakelaar aan, met een net aangemaakte sleutel in de sessie.
AAN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Aan<",
        ">Agent-toegang staat aan<",
        "Uitzetten maakt alle sleutels meteen onbruikbaar.",
        'Sleutel "Claude op laptop" is aangemaakt',
        "Kopieer hem en zet hem in je AI-assistent.",
        "Na sluiten is hij nooit meer zichtbaar",
        "Bewaar hem in de sleutelhanger van je computer",
        'aria-label="Sleutel kopiëren naar klembord"',
        ">Kopiëren<",
        ">Ik heb hem bewaard, sluiten<",
        "gekopieerd = 'Gekopieerd'",
    ),
    "en": (
        ">On<",
        ">Agent access is on<",
        "Turning it off makes all keys unusable immediately.",
        'Key "Claude op laptop" has been created',
        "Copy it and put it in your AI assistant.",
        "Once you close this, it is never visible again",
        "Store it in your computer’s keychain",
        'aria-label="Copy key to clipboard"',
        ">Copy<",
        ">I have saved it, close<",
        "gekopieerd = 'Copied'",
    ),
    "de": (
        ">Ein<",
        ">Agentenzugriff ist eingeschaltet<",
        "Beim Ausschalten sind alle Schlüssel sofort unbrauchbar.",
        "Schlüssel „Claude op laptop“ wurde erstellt",
        "Kopiere ihn und füge ihn in deinen KI-Assistenten ein.",
        "Nach dem Schließen ist er nie mehr sichtbar",
        "Bewahre ihn im Schlüsselbund deines Computers auf",
        'aria-label="Schlüssel in die Zwischenablage kopieren"',
        ">Kopieren<",
        ">Ich habe ihn gespeichert, schließen<",
        "gekopieerd = 'Kopiert'",
    ),
    "fr": (
        ">Activé<",
        ">L’accès agent est activé<",
        "La désactivation rend toutes les clés inutilisables immédiatement.",
        "La clé « Claude op laptop » a été créée",
        "Copiez-la et collez-la dans votre assistant IA.",
        "Une fois fermée, elle ne sera plus jamais visible",
        "Conservez-la dans le trousseau de clés de votre ordinateur",
        'aria-label="Copier la clé dans le presse-papiers"',
        ">Copier<",
        ">Je l’ai enregistrée, fermer<",
        "gekopieerd = 'Copié'",
    ),
}
# Schakelaar aan met sleutels (een actieve en een ingetrokken) en het intrekvenster.
LIJST: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Sleutels (1 actief)<",
        ">Nieuwe sleutel<",
        ">Niet meer actief<",
        ">Bekijk wat de AI-assistenten deden<",
        "Alleen jij als eigenaar ziet deze kaart.",
        "'Sleutel \"%(naam)s\" intrekken?'",
        "De AI-assistent die deze sleutel gebruikt, kan vanaf nu niets meer.",
        "Terugdraaien kan niet.",
        ">Annuleren<",
        ">Intrekken<",
    ),
    "en": (
        ">Keys (1 active)<",
        ">New key<",
        ">No longer active<",
        ">See what the AI assistants did<",
        "Only you, as the owner, see this card.",
        "'Revoke key \"%(naam)s\"?'",
        "The AI assistant that uses this key can do nothing from now on.",
        "This cannot be undone.",
        ">Cancel<",
        ">Revoke<",
    ),
    "de": (
        ">Schlüssel (1 aktiv)<",
        ">Neuer Schlüssel<",
        ">Nicht mehr aktiv<",
        ">Ansehen, was die KI-Assistenten getan haben<",
        "Nur du als Inhaber siehst diese Karte.",
        "'Schlüssel „%(naam)s“ widerrufen?'",
        "Der KI-Assistent, der diesen Schlüssel verwendet, kann ab jetzt nichts mehr tun.",
        "Das lässt sich nicht rückgängig machen.",
        ">Abbrechen<",
        ">Widerrufen<",
    ),
    "fr": (
        ">Clés (1 actives)<",
        ">Nouvelle clé<",
        ">Plus actives<",
        ">Voir ce que les assistants IA ont fait<",
        "Seul vous, en tant que propriétaire, voyez cette carte.",
        "'Révoquer la clé « %(naam)s » ?'",
        "L’assistant IA qui utilise cette clé ne peut plus rien faire à partir de maintenant.",
        "Cette action est irréversible.",
        ">Annuler<",
        ">Révoquer<",
    ),
}
# De rijen van de sleutels: actief (verloopt binnenkort, 1 geweigerd), rustig, ingetrokken, verlopen.
RIJ: dict[str, tuple[str, ...]] = {
    "nl": (
        'aria-label="Begint met mfa_aaaa"',
        "Verloopt<strong>over ",
        "Verloopt op ",
        "Ingetrokken op ",
        "Verlopen op ",
        "Laatst gebruikt ",
        "Nog nooit gebruikt",
        "Afgelopen 7 dagen: 2 aanroepen,<strong>1 geweigerd</strong>",
        "Afgelopen 7 dagen: 1 aanroep ·<a",
        ">Bekijk wat hij deed<",
        '<span class="badge badge-gold">Bestellingen bekijken</span>',
    ),
    "en": (
        'aria-label="Starts with mfa_aaaa"',
        "Expires<strong>in ",
        "Expires on ",
        "Revoked on ",
        "Expired on ",
        "Last used ",
        "Never used yet",
        "Last 7 days: 2 calls,<strong>1 refused</strong>",
        "Last 7 days: 1 call ·<a",
        ">See what it did<",
        '<span class="badge badge-gold">View orders</span>',
    ),
    "de": (
        'aria-label="Beginnt mit mfa_aaaa"',
        "Läuft<strong>in ",
        "</strong>ab (",
        "Widerrufen am ",
        "Abgelaufen am ",
        "Zuletzt verwendet ",
        "Noch nie verwendet",
        "Letzte 7 Tage: 2 Aufrufe,<strong>1 abgelehnt</strong>",
        "Letzte 7 Tage: 1 Aufruf ·<a",
        ">Ansehen, was er getan hat<",
        '<span class="badge badge-gold">Bestellungen ansehen</span>',
    ),
    "fr": (
        'aria-label="Commence par mfa_aaaa"',
        "Expire<strong>dans ",
        "Expire le ",
        "Révoquée le ",
        "Expirée le ",
        "Dernière utilisation : ",
        "Jamais utilisée",
        "7 derniers jours : 2 appels,<strong>refus : 1</strong>",
        "7 derniers jours : 1 appel ·<a",
        ">Voir ce qu’elle a fait<",
        '<span class="badge badge-gold">Voir les commandes</span>',
    ),
}
# Schakelaar aan zonder sleutels.
LEEG: dict[str, tuple[str, ...]] = {
    "nl": ("Er zijn nog geen sleutels. Maak er één aan", ">Sleutel aanmaken<"),
    "en": ("There are no keys yet. Create one for each AI assistant", ">Create key<"),
    "de": (
        "Es gibt noch keine Schlüssel. Erstelle für jeden KI-Assistenten",
        ">Schlüssel erstellen<",
    ),
    "fr": ("Il n’y a pas encore de clés. Créez-en une pour chaque assistant IA", ">Créer une clé<"),
}
# Formulier Nieuwe sleutel.
FORM: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Naam van de sleutel<",
        'placeholder="Bijvoorbeeld: Claude op laptop"',
        "Zo herken je later welke AI-assistent welke sleutel heeft.",
        ">Wat mag deze sleutel?<",
        ">Hoe lang blijft hij geldig?<",
        ">30 dagen<",
        ">60 dagen<",
        ">90 dagen<",
        "Daarna werkt hij niet meer en maak je een nieuwe.",
        ">Bevestig met je 2FA-code<",
        'placeholder="6 cijfers"',
        "De code uit je authenticator-app.",
        ">Bestellingen bekijken<",
        "Telefoonnummers en e-mailadressen ziet de AI-assistent niet.",
        ">Bestelregels aanpassen<",
        "De klant krijgt geen mail.",
        ">Een volle dag toch vullen<",
        "De AI-assistent moet altijd een reden opgeven.",
        "Alleen de eigenaar mag dit recht geven.",
    ),
    "en": (
        ">Name of the key<",
        'placeholder="For example: Claude on laptop"',
        "This is how you recognise later which AI assistant has which key.",
        ">What may this key do?<",
        ">How long does it stay valid?<",
        ">30 days<",
        ">60 days<",
        ">90 days<",
        "After that it stops working and you create a new one.",
        ">Confirm with your 2FA code<",
        'placeholder="6 digits"',
        "The code from your authenticator app.",
        ">View orders<",
        "The AI assistant does not see phone numbers or email addresses.",
        ">Edit order lines<",
        "The customer does not get an email.",
        ">Fill a full day anyway<",
        "The AI assistant must always give a reason.",
        "Only the owner may grant this permission.",
    ),
    "de": (
        ">Name des Schlüssels<",
        'placeholder="Zum Beispiel: Claude auf dem Laptop"',
        "So erkennst du später, welcher KI-Assistent welchen Schlüssel hat.",
        ">Was darf dieser Schlüssel?<",
        ">Wie lange bleibt er gültig?<",
        ">30 Tage<",
        ">60 Tage<",
        ">90 Tage<",
        "Danach funktioniert er nicht mehr und du erstellst einen neuen.",
        ">Bestätige mit deinem 2FA-Code<",
        'placeholder="6 Ziffern"',
        "Der Code aus deiner Authenticator-App.",
        ">Bestellungen ansehen<",
        "Telefonnummern und E-Mail-Adressen sieht der KI-Assistent nicht.",
        ">Bestellpositionen anpassen<",
        "Der Kunde erhält keine E-Mail.",
        ">Einen vollen Tag trotzdem füllen<",
        "Der KI-Assistent muss immer einen Grund angeben.",
        "Nur der Inhaber darf dieses Recht vergeben.",
    ),
    "fr": (
        ">Nom de la clé<",
        'placeholder="Par exemple : Claude sur ordinateur portable"',
        "Vous reconnaîtrez ainsi plus tard quel assistant IA possède quelle clé.",
        ">Que peut faire cette clé ?<",
        ">Combien de temps reste-t-elle valable ?<",
        ">30 jours<",
        ">60 jours<",
        ">90 jours<",
        "Ensuite elle ne fonctionne plus et vous en créez une nouvelle.",
        ">Confirmez avec votre code 2FA<",
        'placeholder="6 chiffres"',
        "Le code de votre application d’authentification.",
        ">Voir les commandes<",
        "L’assistant IA ne voit pas les numéros de téléphone ni les adresses e-mail.",
        ">Modifier les lignes de commande<",
        "Le client ne reçoit pas d’e-mail.",
        ">Remplir quand même un jour complet<",
        "L’assistant IA doit toujours indiquer une raison.",
        "Seul le propriétaire peut accorder ce droit.",
    ),
}
# Log van de AI-assistenten: kop, filters, pagina met regels en lege stand.
LOG_URL = URL + "?agent_log=1"
LOG: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Wat deden de AI-assistenten<",
        ">Terug naar Koppelingen<",
        "Elke keer dat een AI-assistent iets opvraagt of wijzigt",
        ">Sleutel<",
        ">Alle sleutels<",
        ">Wat<",
        ">Alles<",
        ">Uitkomst<",
        ">Van<",
        ">Tot en met<",
        ">Toon<",
        ">Wis filters<",
        "· code 403",
        ">Ouder<",
        "Pagina 1 van 2",
    ),
    "en": (
        ">What the AI assistants did<",
        ">Back to Integrations<",
        "Every time an AI assistant looks something up or changes something",
        ">Key<",
        ">All keys<",
        ">What<",
        ">All<",
        ">Result<",
        ">From<",
        ">Until and including<",
        ">Show<",
        ">Clear filters<",
        "· code 403",
        ">Older<",
        "Page 1 of 2",
    ),
    "de": (
        ">Was die KI-Assistenten getan haben<",
        ">Zurück zu Integrationen<",
        "Jedes Mal, wenn ein KI-Assistent etwas abruft oder ändert",
        ">Schlüssel<",
        ">Alle Schlüssel<",
        ">Was<",
        ">Alle<",
        ">Ergebnis<",
        ">Von<",
        ">Bis einschließlich<",
        ">Anzeigen<",
        ">Filter zurücksetzen<",
        "· Code 403",
        ">Ältere<",
        "Seite 1 von 2",
    ),
    "fr": (
        ">Ce que les assistants IA ont fait<",
        ">Retour aux intégrations<",
        "Chaque fois qu’un assistant IA consulte ou modifie quelque chose",
        ">Clé<",
        ">Toutes les clés<",
        ">Quoi<",
        ">Tout<",
        ">Résultat<",
        ">Du<",
        ">Jusqu’au (inclus)<",
        ">Afficher<",
        ">Effacer les filtres<",
        "· code 403",
        ">Plus anciens<",
        "Page 1 sur 2",
    ),
}
PAGINA_2: dict[str, tuple[str, str]] = {
    "nl": (">Nieuwer<", "Pagina 2 van 2"),
    "en": (">Newer<", "Page 2 of 2"),
    "de": (">Neuere<", "Seite 2 von 2"),
    "fr": (">Plus récents<", "Page 2 sur 2"),
}
# Namen van acties en uitkomsten, in de volgorde van ACTIES en UITKOMSTEN.
ACTIES_TEKST: dict[str, tuple[str, ...]] = {
    "nl": (
        "Verbinding getest",
        "Bestellingen gezocht",
        "Bestelling bekeken",
        "Producten gezocht",
        "Wijziging voorgesteld",
        "Wijziging uitgevoerd",
        "Gelukt",
        "Geweigerd",
        "Sleutel geweigerd",
        ">Fout<",
        "Onbekende sleutel",
    ),
    "en": (
        "Connection tested",
        "Orders searched",
        "Order viewed",
        "Products searched",
        "Change proposed",
        "Change carried out",
        "Succeeded",
        "Refused",
        "Key refused",
        ">Error<",
        "Unknown key",
    ),
    "de": (
        "Verbindung getestet",
        "Bestellungen gesucht",
        "Bestellung angesehen",
        "Produkte gesucht",
        "Änderung vorgeschlagen",
        "Änderung durchgeführt",
        "Erfolgreich",
        "Abgelehnt",
        "Schlüssel abgelehnt",
        ">Fehler<",
        "Unbekannter Schlüssel",
    ),
    "fr": (
        "Connexion testée",
        "Commandes recherchées",
        "Commande consultée",
        "Produits recherchés",
        "Modification proposée",
        "Modification effectuée",
        "Réussi",
        "Refusé",
        "Clé refusée",
        ">Erreur<",
        "Clé inconnue",
    ),
}
LOG_LEEG: dict[str, str] = {
    "nl": "Niets gevonden. Nog geen aanroepen, of geen enkele past bij deze filters.",
    "en": "Nothing found. No calls yet, or none match these filters.",
    "de": "Nichts gefunden. Noch keine Aufrufe, oder keiner passt zu diesen Filtern.",
    "fr": "Rien trouvé. Pas encore d’appels, ou aucun ne correspond à ces filtres.",
}
# Platform uit.
PLATFORM_UIT: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Tijdelijk uit<",
        "Tijdelijk uitgeschakeld door MadeFlow.",
        "Je sleutels werken nu niet",
    ),
    "en": (
        ">Temporarily off<",
        "Temporarily switched off by MadeFlow.",
        "Your keys do not work right now",
    ),
    "de": (
        ">Vorübergehend aus<",
        "Vorübergehend von MadeFlow ausgeschaltet.",
        "Deine Schlüssel funktionieren im Moment nicht",
    ),
    "fr": (
        ">Temporairement désactivé<",
        "Temporairement désactivé par MadeFlow.",
        "Vos clés ne fonctionnent pas pour le moment",
    ),
}
ALLEEN_NL = (
    "Agent-toegang",
    "Tijdelijk uit",
    "Je sleutels werken",
    "Elke wijziging moet je",
    "Na sluiten is hij",
    "Ik heb hem bewaard",
    "Begint met",
    "Verloopt",
    "Laatst gebruikt",
    "Nog nooit gebruikt",
    "Afgelopen 7 dagen",
    "Bekijk wat hij deed",
    "Naam van de sleutel",
    "Hoe lang blijft hij geldig",
    "Bevestig met je 2FA-code",
    "6 cijfers",
    "Bestelregels aanpassen",
    "Een volle dag toch vullen",
    "De klant krijgt geen mail",
    "Wat deden de AI-assistenten",
    "Terug naar Koppelingen",
    "Wis filters",
    "Niets gevonden",
)
# Meldingen na een POST op de kaart.
MELDINGEN: dict[str, dict[str, str]] = {
    "nl": {
        "aan": "Agent-toegang staat aan.",
        "uit": "Agent-toegang staat uit.",
        "intrekken": "Deze sleutel kon niet worden ingetrokken.",
        "code": "De 2FA-code klopt niet. Er is geen sleutel gemaakt.",
        "platform": "Agent-toegang is tijdelijk uitgeschakeld door MadeFlow.",
    },
    "en": {
        "aan": "Agent access is on.",
        "uit": "Agent access is off.",
        "intrekken": "This key could not be revoked.",
        "code": "The 2FA code is not correct. No key was created.",
        "platform": "Agent access has been temporarily switched off by MadeFlow.",
    },
    "de": {
        "aan": "Der Agentenzugriff ist eingeschaltet.",
        "uit": "Der Agentenzugriff ist ausgeschaltet.",
        "intrekken": "Dieser Schlüssel konnte nicht widerrufen werden.",
        "code": "Der 2FA-Code stimmt nicht. Es wurde kein Schlüssel erstellt.",
        "platform": "Der Agentenzugriff wurde vorübergehend von MadeFlow ausgeschaltet.",
    },
    "fr": {
        "aan": "L’accès agent est activé.",
        "uit": "L’accès agent est désactivé.",
        "intrekken": "Cette clé n’a pas pu être révoquée.",
        "code": "Le code 2FA n’est pas correct. Aucune clé n’a été créée.",
        "platform": "L’accès agent a été temporairement désactivé par MadeFlow.",
    },
}


FOUTEN: dict[str, dict[str, str]] = {
    "nl": {
        "regels": "Regels aanpassen kan alleen samen met bestellingen bekijken.",
        "dag": "Een volle dag vullen kan alleen samen met regels aanpassen.",
        "maken": "Alleen een eigenaar van deze bakkerij kan een sleutel maken.",
        "intrekken": "Alleen een eigenaar van deze bakkerij kan een sleutel intrekken.",
        "wijzigen": "Alleen een eigenaar van deze bakkerij kan dit wijzigen.",
        "looptijd": "Kies een looptijd van 30, 60 of 90 dagen.",
        "naam": "Er is al een actieve sleutel met deze naam.",
        "recht": "Kies minstens één recht.",
        "dubbel": "Onbekend of dubbel recht.",
        "overrulen": "Overrulen kan alleen samen met regels aanpassen.",
        "max": "Een sleutel verloopt na hooguit 90 dagen.",
        "toekomst": "De vervaldatum moet in de toekomst liggen.",
    },
    "en": {
        "regels": "Editing lines is only possible together with viewing orders.",
        "dag": "Filling a full day is only possible together with editing lines.",
        "maken": "Only an owner of this bakery can create a key.",
        "intrekken": "Only an owner of this bakery can revoke a key.",
        "wijzigen": "Only an owner of this bakery can change this.",
        "looptijd": "Choose a validity of 30, 60 or 90 days.",
        "naam": "There is already an active key with this name.",
        "recht": "Choose at least one permission.",
        "dubbel": "Unknown or duplicate permission.",
        "overrulen": "Overriding is only possible together with editing lines.",
        "max": "A key expires after 90 days at most.",
        "toekomst": "The expiry date must be in the future.",
    },
    "de": {
        "regels": "Positionen anpassen ist nur zusammen mit Bestellungen ansehen möglich.",
        "dag": "Einen vollen Tag füllen ist nur zusammen mit Positionen anpassen möglich.",
        "maken": "Nur ein Inhaber dieser Bäckerei kann einen Schlüssel erstellen.",
        "intrekken": "Nur ein Inhaber dieser Bäckerei kann einen Schlüssel widerrufen.",
        "wijzigen": "Nur ein Inhaber dieser Bäckerei kann das ändern.",
        "looptijd": "Wähle eine Laufzeit von 30, 60 oder 90 Tagen.",
        "naam": "Es gibt bereits einen aktiven Schlüssel mit diesem Namen.",
        "recht": "Wähle mindestens ein Recht.",
        "dubbel": "Unbekanntes oder doppeltes Recht.",
        "overrulen": "Überschreiben ist nur zusammen mit Positionen anpassen möglich.",
        "max": "Ein Schlüssel läuft nach höchstens 90 Tagen ab.",
        "toekomst": "Das Ablaufdatum muss in der Zukunft liegen.",
    },
    "fr": {
        "regels": "Modifier les lignes n’est possible qu’avec la consultation des commandes.",
        "dag": "Remplir un jour complet n’est possible qu’avec la modification des lignes.",
        "maken": "Seul un propriétaire de cette boulangerie peut créer une clé.",
        "intrekken": "Seul un propriétaire de cette boulangerie peut révoquer une clé.",
        "wijzigen": "Seul un propriétaire de cette boulangerie peut modifier cela.",
        "looptijd": "Choisissez une durée de 30, 60 ou 90 jours.",
        "naam": "Il existe déjà une clé active portant ce nom.",
        "recht": "Choisissez au moins un droit.",
        "dubbel": "Droit inconnu ou en double.",
        "overrulen": "Le dépassement n’est possible qu’avec la modification des lignes.",
        "max": "Une clé expire au bout de 90 jours au maximum.",
        "toekomst": "La date d’expiration doit être dans le futur.",
    },
}


@override_settings(ALLOWED_HOSTS=["*"], AGENT_API_ENABLED=True)
class InstellingenAgentTaalTests(BestellingTaalTestCase):
    def _html(self, taal: str, url: str = URL) -> str:
        client = self.client_voor(taal)
        response = client.get(url)
        self.assertEqual(response.status_code, 200)
        html = re.sub(r"<!--.*?-->", "", response.content.decode(), flags=re.S)
        html = re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)
        return re.sub(r"\s+", " ", re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html)))

    def _controleer(self, teksten: dict[str, tuple[str, ...]], **kw: str) -> None:
        for taal, regels in teksten.items():
            html = self._html(taal, **kw)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for nl in ALLEEN_NL:
                    with self.subTest(taal=taal, nl=nl):
                        self.assertNotIn(nl, html)

    def test_kaart_met_schakelaar_uit(self) -> None:
        self._controleer(UIT)

    def test_kaart_met_schakelaar_aan_en_nieuwe_sleutel(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        for taal in AAN:
            client = self.client_voor(taal)
            session = client.session
            session["agent_nieuw_geheim"] = {"label": "Claude op laptop", "geheim": "mfa_proef"}
            session.save()
            html = self._html(taal)
            for regel in AAN[taal]:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_lijst_met_sleutels_en_intrekvenster(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        nu = timezone.now()
        voor = {
            "tenant": self.tenant,
            "scopes": ["bestellingen.lezen"],
            "verloopt_op": nu + timedelta(days=60),
        }
        AgentToken.objects.create(
            label="Actieve sleutel", token_hash="a" * 64, prefix="mfa_aaaa", **voor
        )
        AgentToken.objects.create(
            label="Oude sleutel", token_hash="b" * 64, prefix="mfa_bbbb", revoked_at=nu, **voor
        )
        self._controleer(LIJST)

    def test_rijen_van_de_sleutels(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        nu = timezone.now()
        voor = {"tenant": self.tenant, "scopes": ["bestellingen.lezen"]}
        actief = AgentToken.objects.create(
            label="Actieve sleutel",
            token_hash="a" * 64,
            prefix="mfa_aaaa",
            verloopt_op=nu + timedelta(days=3),
            last_used_at=nu,
            **voor,
        )
        rustig = AgentToken.objects.create(
            label="Rustige sleutel",
            token_hash="b" * 64,
            prefix="mfa_bbbb",
            verloopt_op=nu + timedelta(days=60),
            **voor,
        )
        AgentToken.objects.create(
            label="Ingetrokken sleutel",
            token_hash="c" * 64,
            prefix="mfa_cccc",
            verloopt_op=nu + timedelta(days=60),
            revoked_at=nu,
            **voor,
        )
        AgentToken.objects.create(
            label="Verlopen sleutel",
            token_hash="d" * 64,
            prefix="mfa_dddd",
            verloopt_op=nu - timedelta(days=1),
            **voor,
        )
        for token, status in ((actief, 200), (actief, 403), (rustig, 200)):
            AgentCallLog.objects.create(
                tenant=self.tenant, token=token, tool="ping", status_code=status, duur_ms=5
            )
        self._controleer(RIJ)

    def test_lege_lijst_met_schakelaar_aan(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        self._controleer(LEEG)

    def test_formulier_nieuwe_sleutel(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        self._controleer(FORM)

    def _post(self, taal: str, data: dict[str, str]) -> str:
        antwoord = self.client_voor(taal).post(URL, data, follow=True)
        html = antwoord.content.decode()
        return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)

    def test_meldingen_per_taal(self) -> None:
        for taal, meldingen in MELDINGEN.items():
            gevallen = {
                "aan": {"agent_toggle": "1", "agent_aan": "1"},
                "uit": {"agent_toggle": "1"},
                "intrekken": {"agent_intrekken": "999999"},
                "code": {
                    "agent_nieuw": "1",
                    "label": "Proef",
                    "scopes": "bestellingen.lezen",
                    "dagen": "30",
                    "code": "000000",
                },
            }
            for naam, data in gevallen.items():
                with self.subTest(taal=taal, melding=naam):
                    if naam == "uit":
                        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
                    self.assertIn(meldingen[naam], self._post(taal, data))

    @override_settings(AGENT_API_ENABLED=False)
    def test_melding_als_platform_uit_staat(self) -> None:
        for taal, meldingen in MELDINGEN.items():
            with self.subTest(taal=taal):
                html = self._post(taal, {"agent_toggle": "1", "agent_aan": "1"})
                self.assertIn(meldingen["platform"], html)
                if taal != "nl":
                    self.assertNotIn(MELDINGEN["nl"]["platform"], html)

    def test_log_per_taal(self) -> None:
        token = AgentToken.objects.create(
            tenant=self.tenant,
            label="Actieve sleutel",
            token_hash="a" * 64,
            prefix="mfa_aaaa",
            scopes=["bestellingen.lezen"],
            verloopt_op=timezone.now() + timedelta(days=30),
        )
        AgentCallLog.objects.bulk_create(
            [
                AgentCallLog(
                    tenant=self.tenant,
                    token=token,
                    tool="ping",
                    status_code=403 if i == 50 else 200,
                    duur_ms=5,
                )
                for i in range(51)
            ]
        )
        self._controleer(LOG, url=LOG_URL)
        for taal, tekst in PAGINA_2.items():
            with self.subTest(taal=taal):
                html = self._html(taal, LOG_URL + "&pagina=2")
                for stuk in tekst:
                    self.assertIn(stuk, html)

    def test_log_namen_van_acties_en_uitkomsten(self) -> None:
        for status, tool in (
            (200, "ping"),
            (403, "voorstel"),
            (401, "bestelling_lezen"),
            (500, "producten_zoeken"),
        ):
            AgentCallLog.objects.create(
                tenant=self.tenant, token=None, tool=tool, status_code=status, duur_ms=5
            )
        alle_nl = {t for t in ACTIES_TEKST["nl"] if t != ">Fout<"}
        for taal, teksten in ACTIES_TEKST.items():
            html = self._html(taal, LOG_URL)
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)
            if taal != "nl":
                for nl in alle_nl:
                    with self.subTest(taal=taal, nl=nl):
                        self.assertNotIn(nl, html)

    def test_log_zonder_regels(self) -> None:
        for taal, tekst in LOG_LEEG.items():
            with self.subTest(taal=taal):
                self.assertIn(tekst, self._html(taal, LOG_URL))
                if taal != "nl":
                    self.assertNotIn(LOG_LEEG["nl"], self._html(taal, LOG_URL))

    @override_settings(AGENT_API_ENABLED=False)
    def test_kaart_als_platform_uit_staat(self) -> None:
        self._controleer(PLATFORM_UIT)

    def test_formuliermeldingen_per_taal(self) -> None:
        gevallen = {
            "regels": ["bestellingen.regels"],
            "dag": ["bestellingen.lezen", "capaciteit.overrulen"],
        }
        for taal, fouten in FOUTEN.items():
            for naam, scopes in gevallen.items():
                with self.subTest(taal=taal, fout=naam):
                    html = self._post(
                        taal,
                        {
                            "agent_nieuw": "1",
                            "label": "Proef",
                            "scopes": scopes,  # type: ignore[dict-item]
                            "dagen": "30",
                            "code": "123456",
                        },
                    )
                    self.assertIn(fouten[naam], html)

    def test_servicefouten_per_taal(self) -> None:
        eigenaar = User.objects.create_user(
            username="agent_eigenaar", password="testpass"
        )  # noqa: S106
        TenantStaff.objects.create(user=eigenaar, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        medewerker = User.objects.create_user(
            username="agent_medewerker", password="testpass"
        )  # noqa: S106
        TenantStaff.objects.create(
            user=medewerker, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE
        )

        def uitgeven(door: User, dagen: int) -> None:
            geef_uit(
                tenant=self.tenant,
                door=door,
                label="Proef",
                scopes=["bestellingen.lezen"],
                dagen=dagen,
            )

        uitgeven(eigenaar, 30)
        for taal, fouten in FOUTEN.items():
            with translation.override(taal):
                with self.assertRaises(PermissionError) as maken:
                    uitgeven(medewerker, 30)
                with self.assertRaises(PermissionError) as intrekken:
                    trek_in(tenant=self.tenant, token_id=1, door=medewerker)
                with self.assertRaises(PermissionError) as wijzigen:
                    zet_ingang(tenant=self.tenant, aan=True, door=medewerker)
                with self.assertRaises(ValueError) as looptijd:
                    uitgeven(eigenaar, 45)
                zonder = AgentToken(tenant=self.tenant, scopes=[], verloopt_op=timezone.now())
                dubbel = AgentToken(tenant=self.tenant, scopes=["x"], verloopt_op=timezone.now())
                overrulen = AgentToken(
                    tenant=self.tenant,
                    scopes=["capaciteit.overrulen"],
                    verloopt_op=timezone.now() + timedelta(days=100),
                )
                te_lang = AgentToken(
                    tenant=self.tenant,
                    scopes=["bestellingen.lezen"],
                    verloopt_op=timezone.now() + timedelta(days=100),
                )
                verleden = AgentToken(
                    tenant=self.tenant,
                    scopes=["bestellingen.lezen"],
                    verloopt_op=timezone.now() - timedelta(days=1),
                )
                meldingen = {
                    "maken": str(maken.exception),
                    "intrekken": str(intrekken.exception),
                    "wijzigen": str(wijzigen.exception),
                    "looptijd": str(looptijd.exception),
                    "recht": str(_clean_fouten(zonder)),
                    "dubbel": str(_clean_fouten(dubbel)),
                    "overrulen": str(_clean_fouten(overrulen)),
                    "max": str(_clean_fouten(te_lang)),
                    "toekomst": str(_clean_fouten(verleden)),
                }
            for naam_fout, tekst in meldingen.items():
                with self.subTest(taal=taal, fout=naam_fout):
                    self.assertIn(fouten[naam_fout], tekst)


def _clean_fouten(token: AgentToken) -> str:
    try:
        token.clean()
    except ValidationError as exc:
        return " ".join(exc.messages)
    return ""
