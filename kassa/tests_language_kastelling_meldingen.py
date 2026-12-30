"""Meldingen en foutteksten achter de kassatelling in vier talen (BO02T025 e.v.)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone, translation

from kassa.models import Kastelling
from kassa.services.kastelling import sla_telling_op
from kassa.tests_kastelling_model import maak_telling
from kassa.tests_language_kastelling import BO_HOST, TaalPaginaTests

# Meldingen en foutteksten achter het telscherm.
ONTVANGEN = {
    "nl": "Telling vastgelegd.",
    "en": "Count saved.",
    "de": "Zählung gespeichert.",
    "fr": "Comptage enregistré.",
}
VELDFOUTEN = {
    "nl": [
        "Kan niet negatief zijn.",
        "Vul een heel getal in.",
        "Vul een geldige datum in.",
        "Vul een geldige tijd in, bijvoorbeeld 18:30.",
    ],
    "en": [
        "Cannot be negative.",
        "Enter a whole number.",
        "Enter a valid date.",
        "Enter a valid time, for example 18:30.",
    ],
    "de": [
        "Darf nicht negativ sein.",
        "Gib eine ganze Zahl ein.",
        "Gib ein gültiges Datum ein.",
        "Gib eine gültige Uhrzeit ein, zum Beispiel 18:30.",
    ],
    "fr": [
        "Ne peut pas être négatif.",
        "Saisissez un nombre entier.",
        "Saisissez une date valide.",
        "Saisissez une heure valide, par exemple 18:30.",
    ],
}
BANK_TE_HOOG = {
    "nl": "Je kunt niet meer naar de bank brengen dan er geteld in de kassalade ligt.",
    "en": "You cannot take more to the bank than was counted in the cash drawer.",
    "de": "Du kannst nicht mehr zur Bank bringen, als in der Kassenlade gezählt wurde.",
    "fr": "Vous ne pouvez pas déposer à la banque plus que ce qui a été compté dans le tiroir-caisse.",
}
TOEKOMST = {
    "nl": "Het beginmoment kan niet in de toekomst liggen.",
    "en": "The start moment cannot be in the future.",
    "de": "Der Startzeitpunkt kann nicht in der Zukunft liegen.",
    "fr": "Le moment de départ ne peut pas être dans le futur.",
}
REDEN_NODIG = {
    "nl": "Een verschil boven de meldgrens moet een reden hebben.",
    "en": "A difference above the reporting limit needs a reason.",
    "de": "Eine Differenz über der Meldegrenze braucht einen Grund.",
    "fr": "Un écart supérieur au seuil de signalement doit avoir une raison.",
}
KETTING_VERSCHOVEN = {
    "nl": "Er is inmiddels een andere telling opgeslagen. Ververs het scherm en tel de kassalade opnieuw,",
    "en": "Another count has been saved in the meantime. Refresh the screen and count the cash drawer again,",
    "de": "Inzwischen wurde eine andere Zählung gespeichert. Aktualisiere die Seite und zähle die Kassenlade erneut,",
    "fr": "Un autre comptage a entre-temps été enregistré. Actualisez l’écran et recomptez le tiroir-caisse,",
}
KETTING_TELMOMENT = {
    "nl": "Telmoment ",
    "en": "Count time ",
    "de": "Der Zählzeitpunkt ",
    "fr": "Le moment du comptage ",
}
KETTING_TELMOMENT_STAART = {
    "nl": " ligt niet na de vorige telling (",
    "en": " is not after the previous count (",
    "de": " liegt nicht nach der vorigen Zählung (",
    "fr": " n’est pas postérieur au comptage précédent (",
}
SERVICE_EERSTE = {
    "nl": [
        "De eerste telling heeft een startbedrag en een beginmoment nodig.",
        "Het beginmoment kan niet na het telmoment liggen.",
    ],
    "en": [
        "The first count needs an opening float and a start moment.",
        "The start moment cannot be after the count time.",
    ],
    "de": [
        "Die erste Zählung braucht einen Anfangsbestand und einen Startzeitpunkt.",
        "Der Startzeitpunkt kann nicht nach dem Zählzeitpunkt liegen.",
    ],
    "fr": [
        "Le premier comptage nécessite un fonds de caisse et un moment de départ.",
        "Le moment de départ ne peut pas être postérieur au moment du comptage.",
    ],
}
EERSTE_TELLING = {
    "coupure_5000": "3",
    "bankafdracht": "0,00",
    "reden": "Eerste telling.",
    "vorige_telling_id": "",
    "begindatum": "2026-07-01",
    "begintijd": "06:00",
    "startbedrag": "0,00",
}


@override_settings(ALLOWED_HOSTS=["*"])
class KastellingMeldingenTests(TaalPaginaTests):
    def test_telling_vastgelegd_in_vier_talen(self) -> None:
        for taal, tekst in ONTVANGEN.items():
            Kastelling.objects.all().delete()
            with self.subTest(taal=taal, schil="kassa"):
                html = self.pagina(taal, "/kassatelling/", data=EERSTE_TELLING)
                self.assertIn(tekst, html)
            Kastelling.objects.all().delete()
            with self.subTest(taal=taal, schil="backoffice"):
                html = self.pagina(
                    taal, reverse("kastelling:tellen"), host=BO_HOST, data=EERSTE_TELLING
                )
                self.assertIn(tekst, html)

    def test_veldfouten_in_vier_talen(self) -> None:
        data = {
            **EERSTE_TELLING,
            "coupure_5000": "-1",
            "coupure_2000": "x",
            "begindatum": "x",
            "begintijd": "x",
            "startbedrag": "-1",
        }
        for taal, teksten in VELDFOUTEN.items():
            html = self.pagina(taal, "/kassatelling/", data=data)
            with self.subTest(taal=taal):
                for tekst in teksten:
                    self.assertIn(tekst, html)
                if taal != "nl":
                    for tekst in VELDFOUTEN["nl"]:
                        self.assertNotIn(tekst, html)

    def test_bankafdracht_te_hoog_en_beginmoment_in_toekomst_in_vier_talen(self) -> None:
        for taal in BANK_TE_HOOG:
            html = self.pagina(
                taal, "/kassatelling/", data={**EERSTE_TELLING, "bankafdracht": "999"}
            )
            with self.subTest(taal=taal, fout="bank"):
                self.assertIn(BANK_TE_HOOG[taal], html)
            html = self.pagina(
                taal, "/kassatelling/", data={**EERSTE_TELLING, "begindatum": "2999-01-01"}
            )
            with self.subTest(taal=taal, fout="toekomst"):
                self.assertIn(TOEKOMST[taal], html)

    def test_verschil_zonder_reden_in_vier_talen(self) -> None:
        for taal, tekst in REDEN_NODIG.items():
            html = self.pagina(taal, "/kassatelling/", data={**EERSTE_TELLING, "reden": ""})
            with self.subTest(taal=taal):
                self.assertIn(tekst, html)

    def test_ketting_verschoven_in_vier_talen(self) -> None:
        maak_telling(self.tenant)
        data = {"coupure_5000": "3", "reden": "Test.", "vorige_telling_id": ""}
        for taal, tekst in KETTING_VERSCHOVEN.items():
            html = self.pagina(taal, "/kassatelling/", data=data)
            with self.subTest(taal=taal):
                self.assertIn(tekst, html)

    def test_telmoment_niet_na_vorige_in_vier_talen(self) -> None:
        vorige = maak_telling(self.tenant, geteld_op=timezone.now() + timedelta(days=1))
        data = {"coupure_5000": "3", "reden": "Test.", "vorige_telling_id": str(vorige.pk)}
        for taal in KETTING_TELMOMENT:
            html = self.pagina(taal, "/kassatelling/", data=data)
            with self.subTest(taal=taal):
                self.assertIn(KETTING_TELMOMENT[taal], html)
                self.assertIn(KETTING_TELMOMENT_STAART[taal], html)

    def test_service_eerste_telling_meldingen_in_vier_talen(self) -> None:
        nu = timezone.now()
        for taal, teksten in SERVICE_EERSTE.items():
            meldingen = []
            with translation.override(taal):
                for startbedrag, beginmoment in (
                    (None, None),
                    (Decimal("0"), nu + timedelta(hours=1)),
                ):
                    with self.assertRaises(ValueError) as fout:
                        sla_telling_op(
                            tenant=self.tenant,
                            actor=None,
                            geteld_op=nu,
                            coupures={"5000": 1},
                            bankafdracht=Decimal("0"),
                            reden="x",
                            meldgrens=Decimal("100"),
                            verwacht_vanaf_moment=None,
                            startbedrag=startbedrag,
                            beginmoment=beginmoment,
                        )
                    meldingen.append(str(fout.exception))
            with self.subTest(taal=taal):
                self.assertEqual(meldingen, teksten)
