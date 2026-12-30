"""Doorgeefformulier van het cadeau en zijn meldingen in de paginataal (COMMIT_49T041)."""

from __future__ import annotations

from gifts import tests_language_cadeau_doorgeven as basis

FORMULIER = {
    "nl": (
        "Wie maak jij blij met een broodje?",
        ">Jouw naam</label>",
        ">Voornaam van de ontvanger</label>",
        ">E-mailadres van de ontvanger</label>",
        ">Bekijk de cadeaumail</button>",
        "Je ziet de mail eerst, pas daarna versturen we hem.",
    ),
    "en": (
        "Who will you make happy with a bread roll?",
        ">Your name</label>",
        ">Recipient’s first name</label>",
        ">Recipient’s email address</label>",
        ">View the gift email</button>",
        "You will see the email first; only then do we send it.",
    ),
    "de": (
        "Wem machst du mit einem Brötchen eine Freude?",
        ">Dein Name</label>",
        ">Geschenkmail ansehen</button>",
    ),
    "fr": (
        "À qui allez-vous faire plaisir avec un petit pain ?",
        ">Votre nom</label>",
        "qui n’est pas inscrit pour autant à nos messages.",
    ),
}
MELDINGEN = {
    "nl": ("Bevestig het doorgeven.", "Dit cadeau kan nu niet worden doorgegeven."),
    "en": ("Confirm passing it on.", "This gift cannot be passed on right now."),
    "de": ("Bestätige das Weitergeben.", "Dieses Geschenk kann gerade nicht weitergegeben werden."),
    "fr": ("Confirmez l’envoi du cadeau.", "Ce cadeau ne peut pas être offert pour le moment."),
}


class CadeauDoorgeefformulierTalenTests(basis.CadeauDoorgevenTalenTests):
    test_voorbeeld_verstuurd_en_al_doorgegeven = None  # type: ignore[assignment]

    def test_formulier_en_meldingen(self) -> None:
        for taal in FORMULIER:
            url = self.gever(f"sam-{taal}@example.com")
            client = self.browser(taal)
            formulier = client.get(url, secure=True).content.decode()
            self.controleer(taal, formulier.replace(" ", " "), FORMULIER[taal])
            data = {"email": f"anne-{taal}@example.com", "giver_name": "Sam", "first_name": "Anne"}
            zonder_keuze = self.post(client, url, data)
            self.assertEqual(zonder_keuze.status_code, 400)
            eigen = {**data, "email": f"sam-{taal}@example.com", "send_requested": "true"}
            geweigerd = self.post(client, url, eigen)
            self.assertEqual(geweigerd.status_code, 400)
            html = (zonder_keuze.content + geweigerd.content).decode()
            self.controleer(taal, html, MELDINGEN[taal])
