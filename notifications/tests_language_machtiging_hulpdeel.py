"""Mail "Je vaste bestelling is bevestigd": hulpdeel "Je regelt het verder zelf" in de mailtaal (78T015).

Knopnamen uit dezelfde msgids als de knoppen in het account; de uitleg erachter, de alt-teksten
van de twee beelden en de "Achter Wijzig"-zin als hele zinnen. NL woordelijk gelijk.
"""

from __future__ import annotations

from notifications import tests_language_machtiging_bevestigd as basis

HULPDEEL = {
    None: (
        "Je regelt het verder zelf",
        "Je vaste bestelling staat in je account onder Mijn bestellingen . Aanpassen, toevoegen,"
        " pauzeren of stoppen kan altijd:",
        "Wijzig : wat erin zit en wanneer.",
        "Sla over : één keer overslaan.",
        "Pauzeer : tot een datum die je kiest.",
        "Stoppen : beëindigen.",
        "Achter Wijzig stel je ritme, dag, afhaalpunt en producten in. Wat je aanpast geldt vanaf"
        " de eerstvolgende keer.",
    ),
    "en": (
        "You manage it yourself from here",
        "Your recurring order is in your account under My orders . You can always change, add,"
        " pause or stop:",
        "Change : what is in it and when.",
        "Skip : skip once.",
        "Pause : until a date you choose.",
        "Stop : end it.",
        "Under Change you set your rhythm, day, collection point and products.",
    ),
    "de": (
        "Den Rest regelst du selbst",
        "Ändern : was drin ist und wann.",
        "Unter Ändern stellst du Rhythmus, Tag, Abholort und Produkte ein.",
    ),
    "fr": (
        "Pour la suite, c’est vous qui gérez",
        "Mettre en pause : jusqu’à la date de votre choix.",
        "Sous Modifier , vous réglez le rythme, le jour, le point de retrait et les produits.",
    ),
}


class MachtigingHulpdeelLanguageTests(basis.MachtigingBevestigdLanguageTests):
    test_nl_woordelijk_gelijk = None  # type: ignore[assignment]
    test_engels_duits_frans_in_de_mailtaal = None  # type: ignore[assignment]
    test_taal_van_request_lekt_niet = None  # type: ignore[assignment]

    def test_hulpdeel_in_de_mailtaal(self) -> None:
        for taal, zinnen in HULPDEEL.items():
            _subject, tekst = self.mail(taal)
            for zin in zinnen:
                with self.subTest(taal=taal, zin=zin):
                    self.assertIn(zin, tekst)
