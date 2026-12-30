"""Kassatelling in vier talen: telscherm, lijst en detail, kassa en backoffice (BO02T013 e.v.)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.urls import reverse

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.forms_kastelling import COUPURE_LABELS, COUPURE_LABELS_SCHERM
from kassa.tests_kastelling_model import TELMOMENT, maak_telling

HOST = "kassa.testbakkerij.nl"
BO_HOST = "backoffice.testbakkerij.nl"

# Eerste telling: nog geen vorige telling, dus beginmoment en startbedrag zijn invulvelden.
TELLEN_EERSTE = {
    "nl": [
        "<title>Kassatelling - ",
        "&larr; Terug naar profiel",
        ">Eerdere tellingen</a>",
        ">Periode</span>",
        "Vanaf het moment hiernaast",
        "Nog geen eerdere telling. Kies vanaf wanneer MadeFlow moet meetellen;",
        "Datum <input",
        'cap">Startbedrag</span>',
        'aria-label="Startbedrag: wat er nu als wisselgeld in de kassalade ligt"',
        "Vul zelf in wat er nu als wisselgeld in de kassalade ligt.",
        "zijn er nog geen contante verkopen.",
    ],
    "en": [
        "<title>Cash count - ",
        "&larr; Back to profile",
        ">Previous counts</a>",
        ">Period</span>",
        "From the moment set below",
        "No previous count yet. Choose from when MadeFlow should start counting;",
        "Date <input",
        'cap">Opening float</span>',
        'aria-label="Opening float: the change that is in the cash drawer now"',
        "Enter the change that is in the cash drawer now.",
        "There have been no cash sales since",
    ],
    "de": [
        "<title>Kassenzählung - ",
        "&larr; Zurück zum Profil",
        ">Frühere Zählungen</a>",
        ">Zeitraum</span>",
        "Ab dem unten gewählten Zeitpunkt",
        "Noch keine frühere Zählung. Wähle, ab wann MadeFlow mitzählen soll;",
        "Datum <input",
        'cap">Anfangsbestand</span>',
        'aria-label="Anfangsbestand: das Wechselgeld, das jetzt in der Kassenlade liegt"',
        "Trage selbst ein, wie viel Wechselgeld jetzt in der Kassenlade liegt.",
        "gibt es noch keine Barverkäufe.",
    ],
    "fr": [
        "<title>Comptage de caisse - ",
        "&larr; Retour au profil",
        ">Comptages précédents</a>",
        ">Période</span>",
        "À partir du moment indiqué ci-dessous",
        "Aucun comptage précédent. Choisissez à partir de quand MadeFlow doit compter ;",
        "Date <input",
        'cap">Fonds de caisse</span>',
        'aria-label="Fonds de caisse : la monnaie qui se trouve actuellement dans le tiroir-caisse"',
        "Saisissez vous-même la monnaie qui se trouve actuellement dans le tiroir-caisse.",
        "il n’y a pas encore de ventes en espèces.",
    ],
}
# Vervolgtelling: periode en startbedrag komen uit de ketting.
TELLEN_VERVOLG = {
    "nl": [
        " t/m ",
        "dagen, loopt door vanaf de vorige telling",
        "restbedrag van de vorige telling",
    ],
    "en": [
        " to ",
        "days, continuing from the previous count",
        "closing float from the previous count",
    ],
    "de": [" bis ", "Tage, läuft ab der vorigen Zählung weiter", "Endbestand der vorigen Zählung"],
    "fr": [" au ", "jours, à partir du comptage précédent", "fonds restant du comptage précédent"],
}


# Onderste deel van het telscherm: totaal, uitkomst, reden, bank, restbedrag.
TELLEN_UITKOMST = {
    "nl": [
        'aria-label="Minder, ',
        'aria-label="Meer, ',
        'kt-footer-label">Totaal geteld</span>',
        ">Klaar met tellen</button>",
        "Contant binnengekomen volgens MadeFlow",
        "<span>Verwacht in de kassalade</span>",
        "<span>Werkelijk geteld</span>",
        "Het systeembedrag bevat alle contante verkopen tot dit moment.",
        'kt-verschil-label">Verschil</span>',
        "Reden voor het verschil",
        ">verplicht</span>",
        'placeholder="Bijvoorbeeld: contant betaald aan een leverancier,',
        ">Nu naar de bank</label>",
        'kt-restbedrag-label">Restbedrag</span>',
        "wordt het startbedrag van de volgende telling",
        ">Telling vastleggen</button>",
    ],
    "en": [
        'aria-label="Fewer, ',
        'aria-label="More, ',
        'kt-footer-label">Total counted</span>',
        ">Done counting</button>",
        "Cash received according to MadeFlow",
        "<span>Expected in the cash drawer</span>",
        "<span>Actually counted</span>",
        "The system amount includes all cash sales up to this moment.",
        'kt-verschil-label">Difference</span>',
        "Reason for the difference",
        ">required</span>",
        'placeholder="For example: cash paid to a supplier,',
        ">To the bank now</label>",
        'kt-restbedrag-label">Closing float</span>',
        "becomes the opening float of the next count",
        ">Save count</button>",
    ],
    "de": [
        'aria-label="Weniger, ',
        'aria-label="Mehr, ',
        'kt-footer-label">Gezählt insgesamt</span>',
        ">Zählen beendet</button>",
        "Bargeld laut MadeFlow eingegangen",
        "<span>In der Kassenlade erwartet</span>",
        "<span>Tatsächlich gezählt</span>",
        "Der Systembetrag enthält alle Barverkäufe bis zu diesem Zeitpunkt.",
        'kt-verschil-label">Differenz</span>',
        "Grund für die Differenz",
        ">Pflichtfeld</span>",
        'placeholder="Zum Beispiel: Bargeld an einen Lieferanten gezahlt,',
        ">Jetzt zur Bank</label>",
        'kt-restbedrag-label">Endbestand</span>',
        "wird zum Anfangsbestand der nächsten Zählung",
        ">Zählung speichern</button>",
    ],
    "fr": [
        'aria-label="Moins, ',
        'aria-label="Plus, ',
        'kt-footer-label">Total compté</span>',
        ">Comptage terminé</button>",
        "Espèces encaissées selon MadeFlow",
        "<span>Attendu dans le tiroir-caisse</span>",
        "<span>Réellement compté</span>",
        "Le montant du système comprend toutes les ventes en espèces",
        'kt-verschil-label">Écart</span>',
        "Raison de l’écart",
        ">obligatoire</span>",
        'placeholder="Par exemple : espèces versées à un fournisseur,',
        ">À la banque maintenant</label>",
        'kt-restbedrag-label">Fonds restant</span>',
        "devient le fonds de caisse du comptage suivant",
        ">Enregistrer le comptage</button>",
    ],
}


# Lijst met eerdere tellingen (kassa), met paginering.
LIJST = {
    "nl": [
        "<title>Eerdere tellingen - ",
        "&larr; Terug naar tellen",
        "Verschil € -12,35, naar de bank € 500,00, rest € 190,83",
        "Pagina 1 van 2",
        " t/m ",
    ],
    "en": [
        "<title>Previous counts - ",
        "&larr; Back to counting",
        "Difference € -12.35, to the bank € 500.00, closing float € 190.83",
        "Page 1 of 2",
        " to ",
    ],
    "de": [
        "<title>Frühere Zählungen - ",
        "&larr; Zurück zum Zählen",
        "Differenz € -12,35, zur Bank € 500,00, Endbestand € 190,83",
        "Seite 1 von 2",
        " bis ",
    ],
    "fr": [
        "<title>Comptages précédents - ",
        "&larr; Retour au comptage",
        "Écart € -12,35, à la banque € 500,00, fonds restant € 190,83",
        "Page 1 sur 2",
        " au ",
    ],
}
LIJST_PAGINA_2 = {
    "nl": ["&larr; Vorige</a>", "Pagina 2 van 2"],
    "en": ["&larr; Previous</a>", "Page 2 of 2"],
    "de": ["&larr; Vorherige</a>", "Seite 2 von 2"],
    "fr": ["&larr; Précédente</a>", "Page 2 sur 2"],
}
LIJST_VOLGENDE = {
    "nl": ["Volgende &rarr;</a>"],
    "en": ["Next &rarr;</a>"],
    "de": ["Nächste &rarr;</a>"],
    "fr": ["Suivante &rarr;</a>"],
}
LIJST_LEEG = {
    "nl": ["Nog geen telling vastgelegd."],
    "en": ["No count has been saved yet."],
    "de": ["Noch keine Zählung gespeichert."],
    "fr": ["Aucun comptage enregistré pour l’instant."],
}


# Een vastgelegde telling teruglezen (kassa).
DETAIL = {
    "nl": [
        "<title>Telling - ",
        "&larr; Terug naar eerdere tellingen",
        ">Download als PDF</a>",
        " t/m ",
        "Vastgelegd op 7 juli 2026, 20:30 door anna. Deze cijfers staan vast.",
        "Wat er in de kassalade lag",
        "<span>Totaal geteld</span>",
        "Klopte het met de kassa?",
        "<span>Startbedrag</span>",
        "<span>Contant binnengekomen volgens MadeFlow</span>",
        "<span>Verwacht in de kassalade</span>",
        'kt-detail-verschil-label">Verschil</span>',
        "Klopte met de kassa.",
        "<span>Naar de bank gebracht</span>",
        "<span>Restbedrag</span>",
    ],
    "en": [
        "<title>Count - ",
        "&larr; Back to previous counts",
        ">Download as PDF</a>",
        " to ",
        "Saved on 7 July 2026, 20:30 by anna. These figures are final.",
        "What was in the cash drawer",
        "<span>Total counted</span>",
        "Did it match the till?",
        "<span>Opening float</span>",
        "<span>Cash received according to MadeFlow</span>",
        "<span>Expected in the cash drawer</span>",
        'kt-detail-verschil-label">Difference</span>',
        "It matched the till.",
        "<span>Taken to the bank</span>",
        "<span>Closing float</span>",
    ],
    "de": [
        "<title>Zählung - ",
        "&larr; Zurück zu den früheren Zählungen",
        ">Als PDF herunterladen</a>",
        " bis ",
        "Gespeichert am 7 Juli 2026, 20:30 von anna. Diese Zahlen stehen fest.",
        "Was in der Kassenlade lag",
        "<span>Gezählt insgesamt</span>",
        "Stimmte es mit der Kasse überein?",
        "<span>Anfangsbestand</span>",
        "<span>Bargeld laut MadeFlow eingegangen</span>",
        "<span>In der Kassenlade erwartet</span>",
        'kt-detail-verschil-label">Differenz</span>',
        "Stimmte mit der Kasse überein.",
        "<span>Zur Bank gebracht</span>",
        "<span>Endbestand</span>",
    ],
    "fr": [
        "<title>Comptage - ",
        "&larr; Retour aux comptages précédents",
        ">Télécharger en PDF</a>",
        " au ",
        "Enregistré le 7 juillet 2026, 20:30 par anna. Ces chiffres sont définitifs.",
        "Ce qu’il y avait dans le tiroir-caisse",
        "<span>Total compté</span>",
        "Est-ce que cela correspondait à la caisse ?",
        "<span>Fonds de caisse</span>",
        "<span>Espèces encaissées selon MadeFlow</span>",
        "<span>Attendu dans le tiroir-caisse</span>",
        'kt-detail-verschil-label">Écart</span>',
        "Correspondait à la caisse.",
        "<span>Déposé à la banque</span>",
        "<span>Fonds restant</span>",
    ],
}
DETAIL_ZONDER_NAAM = {
    "nl": ["Vastgelegd op 7 juli 2026, 20:30. Deze cijfers staan vast."],
    "en": ["Saved on 7 July 2026, 20:30. These figures are final."],
    "de": ["Gespeichert am 7 Juli 2026, 20:30. Diese Zahlen stehen fest."],
    "fr": ["Enregistré le 7 juillet 2026, 20:30. Ces chiffres sont définitifs."],
}


# Backoffice-telscherm (eerste telling en vervolg).
BO_TELLEN_EERSTE = {
    "nl": [
        ">Eerdere tellingen</a>",
        "Tel de kassalade en leg hem naast wat de kassa aan contant geld zag.",
        ">Periode</h2>",
        ">Tijdvak</span>",
        "Nog geen eerdere telling. Kies vanaf wanneer MadeFlow moet meetellen;",
        ">Vanaf welke dag</label>",
        ">Vanaf hoe laat</label>",
        "Startbedrag (wisselgeld dat nu in de kassalade ligt)",
        "zijn er nog geen contante verkopen.",
        '<span class="form-label">Totaal geteld</span>',
        ">Klaar met tellen</button>",
        ">Klopt de telling met de kassa?</h2>",
        "<span>Startbedrag</span>",
        "Contant binnengekomen volgens MadeFlow (vanaf ",
        "<span>Verwacht in de kassalade</span>",
        "<span>Werkelijk geteld</span>",
        "Het systeembedrag bevat alle contante verkopen tot dit moment.",
        'kt-verschil-label">Verschil</span>',
        "Reden voor het verschil",
        ">verplicht</span>",
        'placeholder="Bijvoorbeeld: contant betaald aan een leverancier,',
        ">Nu naar de bank</label>",
        "<span>Restbedrag (startbedrag van de volgende telling)</span>",
        ">Telling vastleggen</button>",
    ],
    "en": [
        ">Previous counts</a>",
        "Count the cash drawer and compare it with the cash the till recorded.",
        ">Period</h2>",
        ">Time span</span>",
        "No previous count yet. Choose from when MadeFlow should start counting;",
        ">From which day</label>",
        ">From what time</label>",
        "Opening float (change currently in the cash drawer)",
        "There have been no cash sales since",
        '<span class="form-label">Total counted</span>',
        ">Done counting</button>",
        ">Does the count match the till?</h2>",
        "<span>Opening float</span>",
        "Cash received according to MadeFlow (from ",
        "<span>Expected in the cash drawer</span>",
        "<span>Actually counted</span>",
        "The system amount includes all cash sales up to this moment.",
        'kt-verschil-label">Difference</span>',
        "Reason for the difference",
        ">required</span>",
        'placeholder="For example: cash paid to a supplier,',
        ">To the bank now</label>",
        "<span>Closing float (opening float of the next count)</span>",
        ">Save count</button>",
    ],
    "de": [
        ">Frühere Zählungen</a>",
        "Zähle die Kassenlade und vergleiche sie mit dem Bargeld, das die Kasse erfasst hat.",
        ">Zeitraum</h2>",
        ">Zeitspanne</span>",
        "Noch keine frühere Zählung. Wähle, ab wann MadeFlow mitzählen soll;",
        ">Ab welchem Tag</label>",
        ">Ab wie viel Uhr</label>",
        "Anfangsbestand (Wechselgeld, das jetzt in der Kassenlade liegt)",
        "gibt es noch keine Barverkäufe.",
        '<span class="form-label">Gezählt insgesamt</span>',
        ">Zählen beendet</button>",
        ">Stimmt die Zählung mit der Kasse überein?</h2>",
        "<span>Anfangsbestand</span>",
        "Bargeld laut MadeFlow eingegangen (ab ",
        "<span>In der Kassenlade erwartet</span>",
        "<span>Tatsächlich gezählt</span>",
        "Der Systembetrag enthält alle Barverkäufe bis zu diesem Zeitpunkt.",
        'kt-verschil-label">Differenz</span>',
        "Grund für die Differenz",
        ">Pflichtfeld</span>",
        'placeholder="Zum Beispiel: Bargeld an einen Lieferanten gezahlt,',
        ">Jetzt zur Bank</label>",
        "<span>Endbestand (Anfangsbestand der nächsten Zählung)</span>",
        ">Zählung speichern</button>",
    ],
    "fr": [
        ">Comptages précédents</a>",
        "Comptez le tiroir-caisse et comparez-le avec les espèces enregistrées par la caisse.",
        ">Période</h2>",
        ">Intervalle</span>",
        "Aucun comptage précédent. Choisissez à partir de quand MadeFlow doit compter ;",
        ">À partir de quel jour</label>",
        ">À partir de quelle heure</label>",
        "Fonds de caisse (monnaie actuellement dans le tiroir-caisse)",
        "il n’y a pas encore de ventes en espèces.",
        '<span class="form-label">Total compté</span>',
        ">Comptage terminé</button>",
        ">Le comptage correspond-il à la caisse ?</h2>",
        "<span>Fonds de caisse</span>",
        "Espèces encaissées selon MadeFlow (à partir du ",
        "<span>Attendu dans le tiroir-caisse</span>",
        "<span>Réellement compté</span>",
        "Le montant du système comprend toutes les ventes en espèces",
        'kt-verschil-label">Écart</span>',
        "Raison de l’écart",
        ">obligatoire</span>",
        'placeholder="Par exemple : espèces versées à un fournisseur,',
        ">À la banque maintenant</label>",
        "<span>Fonds restant (fonds de caisse du comptage suivant)</span>",
        ">Enregistrer le comptage</button>",
    ],
}
BO_TELLEN_VERVOLG = {
    "nl": [
        " t/m ",
        " dagen, doorlopend vanaf de vorige telling.",
        ", het restbedrag van de vorige telling.",
    ],
    "en": [
        " to ",
        " days, continuing from the previous count.",
        ", the closing float of the previous count.",
    ],
    "de": [
        " bis ",
        " Tage, fortlaufend ab der vorigen Zählung.",
        ", der Endbestand der vorigen Zählung.",
    ],
    "fr": [
        " au ",
        " jours, à la suite du comptage précédent.",
        ", le fonds restant du comptage précédent.",
    ],
}


# Backoffice: lijst met eerdere tellingen.
BO_LIJST = {
    "nl": [
        "Eerdere tellingen -",
        ">Eerdere tellingen</h1>",
        ">Nieuwe telling</a>",
        "<th>Periode</th>",
        'kt-kolom-bedrag">Geteld</th>',
        'kt-kolom-bedrag">Naar de bank</th>',
        'kt-kolom-bedrag">Restbedrag</th>',
        'kt-kolom-bedrag">Verschil</th>',
        "door anna</span>",
        " t/m ",
        ">Volgende</a>",
        "Pagina 1 van 2",
    ],
    "en": [
        "Previous counts -",
        ">Previous counts</h1>",
        ">New count</a>",
        "<th>Period</th>",
        'kt-kolom-bedrag">Counted</th>',
        'kt-kolom-bedrag">To the bank</th>',
        'kt-kolom-bedrag">Closing float</th>',
        'kt-kolom-bedrag">Difference</th>',
        "by anna</span>",
        " to ",
        ">Next</a>",
        "Page 1 of 2",
    ],
    "de": [
        "Frühere Zählungen -",
        ">Frühere Zählungen</h1>",
        ">Neue Zählung</a>",
        "<th>Zeitraum</th>",
        'kt-kolom-bedrag">Gezählt</th>',
        'kt-kolom-bedrag">Zur Bank</th>',
        'kt-kolom-bedrag">Endbestand</th>',
        'kt-kolom-bedrag">Differenz</th>',
        "von anna</span>",
        " bis ",
        ">Nächste</a>",
        "Seite 1 von 2",
    ],
    "fr": [
        "Comptages précédents -",
        ">Comptages précédents</h1>",
        ">Nouveau comptage</a>",
        "<th>Période</th>",
        'kt-kolom-bedrag">Compté</th>',
        'kt-kolom-bedrag">À la banque</th>',
        'kt-kolom-bedrag">Fonds restant</th>',
        'kt-kolom-bedrag">Écart</th>',
        "par anna</span>",
        " au ",
        ">Suivante</a>",
        "Page 1 sur 2",
    ],
}
BO_LIJST_PAGINA_2 = {
    "nl": [">Vorige</a>"],
    "en": [">Previous</a>"],
    "de": [">Vorherige</a>"],
    "fr": [">Précédente</a>"],
}
BO_LIJST_LEEG = {
    "nl": ["Nog geen telling vastgelegd. Tel de kassalade en leg de eerste vast."],
    "en": ["No count has been saved yet. Count the cash drawer and save the first one."],
    "de": ["Noch keine Zählung gespeichert. Zähle die Kassenlade und speichere die erste."],
    "fr": [
        "Aucun comptage enregistré pour l’instant. Comptez le tiroir-caisse et enregistrez le premier."
    ],
}


# Backoffice: vastgelegde telling teruglezen.
BO_DETAIL = {
    "nl": [
        "Telling -",
        "Telling 1 juli t/m 7 juli 2026",
        ">Terug naar de lijst</a>",
        "Vastgelegd op 7 juli 2026, 20:30 door anna. Deze cijfers staan vast en worden nooit opnieuw berekend.",
        ">Wat er in de kassalade lag</h2>",
        "<span>Totaal geteld</span>",
        ">Klopte het met de kassa?</h2>",
        "<span>Startbedrag</span>",
        "<span>Contant binnengekomen volgens MadeFlow</span>",
        "<span>Verwacht in de kassalade</span>",
        "<span>Werkelijk geteld</span>",
        'kt-verschil-label">Verschil</span>',
        "Klopte met de kassa.",
        "<span>Naar de bank gebracht</span>",
        "<span>Restbedrag (startbedrag van de volgende telling)</span>",
    ],
    "en": [
        "Count -",
        "Count 1 July to 7 July 2026",
        ">Back to the list</a>",
        "Saved on 7 July 2026, 20:30 by anna. These figures are final and are never recalculated.",
        ">What was in the cash drawer</h2>",
        "<span>Total counted</span>",
        ">Did it match the till?</h2>",
        "<span>Opening float</span>",
        "<span>Cash received according to MadeFlow</span>",
        "<span>Expected in the cash drawer</span>",
        "<span>Actually counted</span>",
        'kt-verschil-label">Difference</span>',
        "It matched the till.",
        "<span>Taken to the bank</span>",
        "<span>Closing float (opening float of the next count)</span>",
    ],
    "de": [
        "Zählung -",
        "Zählung 1 Juli bis 7 Juli 2026",
        ">Zurück zur Liste</a>",
        "Gespeichert am 7 Juli 2026, 20:30 von anna. Diese Zahlen stehen fest und werden nie neu berechnet.",
        ">Was in der Kassenlade lag</h2>",
        "<span>Gezählt insgesamt</span>",
        ">Stimmte es mit der Kasse überein?</h2>",
        "<span>Anfangsbestand</span>",
        "<span>Bargeld laut MadeFlow eingegangen</span>",
        "<span>In der Kassenlade erwartet</span>",
        "<span>Tatsächlich gezählt</span>",
        'kt-verschil-label">Differenz</span>',
        "Stimmte mit der Kasse überein.",
        "<span>Zur Bank gebracht</span>",
        "<span>Endbestand (Anfangsbestand der nächsten Zählung)</span>",
    ],
    "fr": [
        "Comptage -",
        "Comptage du 1 juillet au 7 juillet 2026",
        ">Retour à la liste</a>",
        "Enregistré le 7 juillet 2026, 20:30 par anna. Ces chiffres sont définitifs et ne sont jamais recalculés.",
        ">Ce qu’il y avait dans le tiroir-caisse</h2>",
        "<span>Total compté</span>",
        ">Est-ce que cela correspondait à la caisse ?</h2>",
        "<span>Fonds de caisse</span>",
        "<span>Espèces encaissées selon MadeFlow</span>",
        "<span>Attendu dans le tiroir-caisse</span>",
        "<span>Réellement compté</span>",
        'kt-verschil-label">Écart</span>',
        "Correspondait à la caisse.",
        "<span>Déposé à la banque</span>",
        "<span>Fonds restant (fonds de caisse du comptage suivant)</span>",
    ],
}
BO_DETAIL_ZONDER_NAAM = {
    "nl": [
        "Vastgelegd op 7 juli 2026, 20:30. Deze cijfers staan vast en worden nooit opnieuw berekend."
    ],
    "en": ["Saved on 7 July 2026, 20:30. These figures are final and are never recalculated."],
    "de": [
        "Gespeichert am 7 Juli 2026, 20:30. Diese Zahlen stehen fest und werden nie neu berechnet."
    ],
    "fr": [
        "Enregistré le 7 juillet 2026, 20:30. Ces chiffres sont définitifs et ne sont jamais recalculés."
    ],
}


# Coupure-labels en kolomtitels op het telscherm en in het detail.
COUPURES = {
    "nl": ["Aantal briefjes van 500 euro", "Aantal munten van 50 cent"],
    "en": ["Number of 500 euro notes", "Number of 50 cent coins"],
    "de": ["Anzahl 500-Euro-Scheine", "Anzahl 50-Cent-Münzen"],
    "fr": ["Nombre de billets de 500 euros", "Nombre de pièces de 50 centimes"],
}
GROEPEN = {
    "nl": [">Briefjes<", ">Munten<"],
    "en": [">Notes<", ">Coins<"],
    "de": [">Scheine<", ">Münzen<"],
    "fr": [">Billets<", ">Pièces<"],
}
COUPURES_ARIA = {
    "nl": 'aria-label="Minder, aantal briefjes van 500 euro"',
    "en": 'aria-label="Fewer, number of 500 euro notes"',
    "de": 'aria-label="Weniger, anzahl 500-euro-scheine"',
    "fr": 'aria-label="Moins, nombre de billets de 500 euros"',
}
COUPURES_ALLE = {
    "en": "Number of 1 euro coins|Number of 1 cent coins|Number of 5 euro notes",
    "de": "Anzahl 1-Euro-Münzen|Anzahl 1-Cent-Münzen|Anzahl 5-Euro-Scheine",
    "fr": "Nombre de pièces de 1 euro|Nombre de pièces de 1 centime|Nombre de billets de 5 euros",
}


@override_settings(ALLOWED_HOSTS=["*"])
class TaalPaginaTests(MadeFlowTestCase):
    """Gedeelde hulp: pagina's als kassamedewerker met een eigen taalvoorkeur ophalen."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["domain", "language_pack"])
        TenantRoutingMiddleware.invalidate_cache()

    def pagina(
        self,
        taal: str,
        pad: str,
        host: str = HOST,
        data: dict[str, str] | None = None,
        status: int = 200,
    ) -> str:
        """Pagina als nieuwe kassamedewerker met eigen taalvoorkeur (na inloggen telt die)."""
        user = User.objects.create_user(
            username=f"telling_{taal}_{User.objects.count()}", password="kassa-wachtwoord-1"
        )  # noqa: S106
        TenantStaff.objects.create(
            user=user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
            # De kassarechten aan (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT): standaard staan ze uit.
            mag_derving=True,
            mag_kastelling=True,
            mag_dagrapport=True,
            language_preference=taal if taal != "nl" else "",
        )
        client = Client()
        client.force_login(user)
        if data is None:
            response = client.get(pad, HTTP_HOST=host)
        else:
            response = client.post(pad, data, HTTP_HOST=host, follow=True)
        self.assertEqual(response.status_code, status)
        return " ".join(response.content.decode().split())

    def controleer(
        self, pagina: dict[str, list[str]], pad: str, nl_weg: int = 99, host: str = HOST
    ) -> None:
        for taal, teksten in pagina.items():
            html = self.pagina(taal, pad, host)
            with self.subTest(taal=taal):
                self.assertIn(f'<html lang="{taal}">', html)
                for tekst in teksten:
                    self.assertIn(" ".join(tekst.split()), " ".join(html.split()))
                if taal != "nl":
                    for tekst in pagina["nl"][:nl_weg]:
                        if tekst not in teksten:
                            self.assertNotIn(tekst, html)


@override_settings(ALLOWED_HOSTS=["*"])
class KastellingLanguageTests(TaalPaginaTests):
    def test_telscherm_eerste_telling_in_vier_talen(self) -> None:
        self.controleer(TELLEN_EERSTE, "/kassatelling/")

    def test_telscherm_uitkomst_in_vier_talen(self) -> None:
        self.controleer(TELLEN_UITKOMST, "/kassatelling/")

    def test_telscherm_vervolgtelling_in_vier_talen(self) -> None:
        maak_telling(self.tenant)
        self.controleer(TELLEN_VERVOLG, "/kassatelling/")

    def test_lijst_in_vier_talen(self) -> None:
        for i in range(26):
            maak_telling(self.tenant, geteld_op=TELMOMENT + timedelta(days=i))
        self.controleer(LIJST, "/kassatelling/eerdere/")
        self.controleer(LIJST_VOLGENDE, "/kassatelling/eerdere/")
        self.controleer(LIJST_PAGINA_2, "/kassatelling/eerdere/?page=2")

    def test_lijst_leeg_in_vier_talen(self) -> None:
        self.controleer(LIJST_LEEG, "/kassatelling/eerdere/")

    def test_detail_in_vier_talen(self) -> None:
        telling = maak_telling(self.tenant)
        telling.meldgrens = Decimal("50.00")
        telling.aangemaakt_door = User.objects.create_user(
            username="anna", password="x"
        )  # noqa: S106
        telling.save()
        self.controleer(DETAIL, f"/kassatelling/{telling.pk}/")

    def test_detail_zonder_naam_in_vier_talen(self) -> None:
        telling = maak_telling(self.tenant)
        self.controleer(DETAIL_ZONDER_NAAM, f"/kassatelling/{telling.pk}/")

    def test_backoffice_telscherm_eerste_telling_in_vier_talen(self) -> None:
        self.controleer(BO_TELLEN_EERSTE, reverse("kastelling:tellen"), host=BO_HOST)

    def test_backoffice_telscherm_vervolgtelling_in_vier_talen(self) -> None:
        maak_telling(self.tenant)
        self.controleer(BO_TELLEN_VERVOLG, reverse("kastelling:tellen"), host=BO_HOST)

    def test_backoffice_lijst_in_vier_talen(self) -> None:
        anna = User.objects.create_user(username="anna", password="x")  # noqa: S106
        for i in range(26):
            telling = maak_telling(self.tenant, geteld_op=TELMOMENT + timedelta(days=i))
            telling.aangemaakt_door = anna
            telling.save()
        self.controleer(BO_LIJST, reverse("kastelling:lijst"), host=BO_HOST)
        self.controleer(BO_LIJST_PAGINA_2, reverse("kastelling:lijst") + "?page=2", host=BO_HOST)

    def test_backoffice_lijst_leeg_in_vier_talen(self) -> None:
        self.controleer(BO_LIJST_LEEG, reverse("kastelling:lijst"), host=BO_HOST)

    def test_backoffice_detail_in_vier_talen(self) -> None:
        telling = maak_telling(self.tenant)
        telling.meldgrens = Decimal("50.00")
        telling.aangemaakt_door = User.objects.create_user(
            username="anna", password="x"
        )  # noqa: S106
        telling.save()
        self.controleer(BO_DETAIL, reverse("kastelling:detail", args=[telling.pk]), host=BO_HOST)

    def test_backoffice_detail_zonder_naam_in_vier_talen(self) -> None:
        telling = maak_telling(self.tenant)
        self.controleer(
            BO_DETAIL_ZONDER_NAAM, reverse("kastelling:detail", args=[telling.pk]), host=BO_HOST
        )

    def test_coupure_labels_in_vier_talen(self) -> None:
        telling = maak_telling(self.tenant)
        paden = (
            ("/kassatelling/", HOST),
            (f"/kassatelling/{telling.pk}/", HOST),
            (reverse("kastelling:tellen"), BO_HOST),
            (reverse("kastelling:detail", args=[telling.pk]), BO_HOST),
        )
        for pad, host in paden:
            self.controleer(COUPURES, pad, host=host)
        for pad, host in paden[::2]:
            self.controleer(GROEPEN, pad, host=host)
        for taal, tekst in COUPURES_ARIA.items():
            self.assertIn(tekst, self.pagina(taal, "/kassatelling/"))
        for taal, labels in COUPURES_ALLE.items():
            html = self.pagina(taal, "/kassatelling/")
            for label in labels.split("|"):
                self.assertIn(label, html)

    def test_schermlabels_in_het_nederlands_gelijk_aan_de_pdf_labels(self) -> None:
        for sleutel, tekst in COUPURE_LABELS.items():
            self.assertEqual(str(COUPURE_LABELS_SCHERM[sleutel]), tekst)
