"""Toegangs- en profielpagina's van de kassa in vier talen (BO02T001 e.v.)."""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import PermissionDenied
from django.test import Client, RequestFactory, override_settings
from django.utils import timezone, translation
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, enroll_device, get_active_device
from kassa.views import permission_denied

HOST = "kassa.testbakkerij.nl"

LOGIN = {
    "nl": [
        "Inloggen op de kassa",
        "Meld je een keer aan met je wachtwoord op dit apparaat.",
        "Onthoud mij op dit apparaat",
        "Daarna log je hier in met alleen je pincode.",
        "Voer je wachtwoord in",
    ],
    "en": [
        "Log in to the till",
        "Sign in once with your password on this device.",
        "Remember me on this device",
        "After that, you log in here with just your PIN.",
        "Enter your password",
    ],
    "de": [
        "Anmeldung an der Kasse",
        "Melde dich einmal mit deinem Passwort auf diesem Gerät an.",
        "Auf diesem Gerät angemeldet bleiben",
        "Danach meldest du dich hier nur noch mit deiner PIN an.",
        "Passwort",
    ],
    "fr": [
        "Connexion à la caisse",
        "Connectez-vous une fois avec votre mot de passe sur cet appareil.",
        "Se souvenir de moi sur cet appareil",
        "Ensuite, vous vous connectez ici avec votre seul code PIN.",
        "Mot de passe",
    ],
}

PIN_TOKEN = "tok_taal_toegang_tablet"

PIN_ONTGRENDEL = {
    "nl": [
        "Voer je pincode in",
        'aria-label="Wissen"',
        'aria-label="Pincode, 6 cijfers"',
        "Inloggen met wachtwoord",
    ],
    "en": [
        "Enter your PIN",
        'aria-label="Delete"',
        'aria-label="PIN, 6 digits"',
        "Log in with password",
    ],
    "de": [
        "Gib deine PIN ein",
        'aria-label="Löschen"',
        'aria-label="PIN, 6 Ziffern"',
        "Mit Passwort anmelden",
    ],
    "fr": [
        "Saisissez votre code PIN",
        'aria-label="Effacer"',
        'aria-label="Code PIN, 6 chiffres"',
        "Se connecter avec un mot de passe",
    ],
}
PIN_VERGRENDELD = {
    "nl": [
        "Te veel pogingen",
        "Log opnieuw in met je wachtwoord om weer een pincode te kunnen gebruiken.",
    ],
    "en": ["Too many attempts", "Log in again with your password to use a PIN again."],
    "de": [
        "Zu viele Versuche",
        "Melde dich erneut mit deinem Passwort an, um wieder eine PIN verwenden zu können.",
    ],
    "fr": [
        "Trop de tentatives",
        "Reconnectez-vous avec votre mot de passe pour pouvoir utiliser à nouveau un code PIN.",
    ],
}

PIN_INSTELLEN = {
    "nl": [
        "Stap 1 van 2",
        "Stel je pincode in voor dit apparaat",
        "Herhaal je pincode",
        "Met deze 6 cijfers herkent de kassa straks dat jij het bent.",
        ">Opslaan</button>",
    ],
    "en": [
        "Step 1 of 2",
        "Set your PIN for this device",
        "Repeat your PIN",
        "With these 6 digits the till will recognise you later.",
        ">Save</button>",
    ],
    "de": [
        "Schritt 1 von 2",
        "Lege deine PIN für dieses Gerät fest",
        "Wiederhole deine PIN",
        "Mit diesen 6 Ziffern erkennt die Kasse dich künftig.",
        ">Speichern</button>",
    ],
    "fr": [
        "Étape 1 sur 2",
        "Définissez votre code PIN pour cet appareil",
        "Répétez votre code PIN",
        "Avec ces 6 chiffres, la caisse vous reconnaîtra par la suite.",
        ">Enregistrer</button>",
    ],
}
WACHTWOORD_INSTELLEN = {
    "nl": [
        "Kies een wachtwoord om in te loggen op de kassa.",
        'placeholder="Kies een wachtwoord"',
        ">Wachtwoord opslaan</button>",
    ],
    "en": [
        "Choose a password to log in to the till.",
        'placeholder="Choose a password"',
        ">Save password</button>",
    ],
    "de": [
        "Wähle ein Passwort, um dich an der Kasse anzumelden.",
        'placeholder="Wähle ein Passwort"',
        ">Passwort speichern</button>",
    ],
    "fr": [
        "Choisissez un mot de passe pour vous connecter à la caisse.",
        'placeholder="Choisissez un mot de passe"',
        ">Enregistrer le mot de passe</button>",
    ],
}
WACHTWOORD_ONGELDIG = {
    "nl": ">Naar inloggen</a>",
    "en": ">Go to log in</a>",
    "de": ">Zur Anmeldung</a>",
    "fr": ">Aller à la connexion</a>",
}

PROFIEL = {
    "nl": [
        "Mijn profiel",
        "Terug naar kassa",
        ">Voornaam</label>",
        ">E-mailadres</span>",
        ">Uitloggen</button>",
        "Naar de backoffice",
        ">In de kassa</span>",
        "Derving invoeren en de dag afsluiten",
        "De kassalade tellen",
        "Omzet, gasten en betaalwijzen per dag",
    ],
    "en": [
        "My profile",
        "Back to the till",
        ">First name</label>",
        ">Email address</span>",
        ">Log out</button>",
        "Go to the back office",
        ">At the till</span>",
        "Enter waste and close the day",
        "Count the drawer",
        "Revenue, guests and payment methods per day",
    ],
    "de": [
        "Mein Profil",
        "Zurück zur Kasse",
        ">Vorname</label>",
        ">E-Mail-Adresse</span>",
        ">Abmelden</button>",
        "Zum Backoffice",
        ">An der Kasse</span>",
        "Schwund erfassen und den Tag abschließen",
        "Die Lade zählen",
        "Umsatz, Gäste und Zahlungsarten pro Tag",
    ],
    "fr": [
        "Mon profil",
        "Retour à la caisse",
        ">Prénom</label>",
        ">Adresse e-mail</span>",
        ">Se déconnecter</button>",
        "Aller au back-office",
        ">À la caisse</span>",
        "Saisir les pertes et clôturer la journée",
        "Compter le tiroir",
        "clients et moyens de paiement par jour",
    ],
}

GEEN_TOEGANG = {
    "nl": ["Geen toegang", "Vraag de eigenaar van", "Uitloggen en opnieuw inloggen"],
    "en": ["No access", "Ask the owner of", "Log out and log in again"],
    "de": ["Kein Zugriff", "Bitte den Inhaber von", "Abmelden und erneut anmelden"],
    "fr": ["Accès refusé", "Demandez au propriétaire de", "Se déconnecter et se reconnecter"],
}
SESSIE_VERLOPEN = {
    "nl": ["Sessie verlopen", "De kassa stond te lang open", "Kassa herladen"],
    "en": ["Session expired", "The till was open for too long", "Reload the till"],
    "de": ["Sitzung abgelaufen", "Die Kasse war zu lange geöffnet", "Kasse neu laden"],
    "fr": ["Session expirée", "La caisse est restée ouverte trop longtemps", "Recharger la caisse"],
}

MELDINGEN = {
    "nl": {
        "pin_fout": "Onjuiste pincode - nog",
        "pin_formaat": "Voer je pincode van 6 cijfers in.",
        "ongelijk": "De pincodes zijn niet gelijk.",
        "leeg": "Vul een pincode van 6 cijfers in.",
        "kort": "De pincode moet precies 6 cijfers zijn.",
        "login": "Dit account hoort niet bij de kassa van deze bakkerij.",
        "naam": "Je voornaam is opgeslagen.",
        "kassa": "Je hebt geen toegang tot de kassa.",
    },
    "en": {
        "pin_fout": "Incorrect PIN - 4 attempts left.",
        "pin_formaat": "Enter your 6-digit PIN.",
        "ongelijk": "The PINs do not match.",
        "leeg": "Enter a 6-digit PIN.",
        "kort": "The PIN must be exactly 6 digits.",
        "login": "This account does not belong to the till of this bakery.",
        "naam": "Your first name has been saved.",
        "kassa": "You don’t have access to the till.",
    },
    "de": {
        "pin_fout": "Falsche PIN - noch 4 Versuche.",
        "pin_formaat": "Gib deine 6-stellige PIN ein.",
        "ongelijk": "Die PINs stimmen nicht überein.",
        "leeg": "Gib eine 6-stellige PIN ein.",
        "kort": "Die PIN muss genau 6 Ziffern haben.",
        "login": "Dieses Konto gehört nicht zur Kasse dieser Bäckerei.",
        "naam": "Dein Vorname wurde gespeichert.",
        "kassa": "Du hast keinen Zugriff auf die Kasse.",
    },
    "fr": {
        "pin_fout": "Code PIN incorrect - encore 4 tentatives.",
        "pin_formaat": "Saisissez votre code PIN à 6 chiffres.",
        "ongelijk": "Les codes PIN ne sont pas identiques.",
        "leeg": "Saisissez un code PIN à 6 chiffres.",
        "kort": "Le code PIN doit comporter exactement 6 chiffres.",
        "login": "Ce compte n’appartient pas à la caisse de cette boulangerie.",
        "naam": "Votre prénom a été enregistré.",
        "kassa": "Vous n’avez pas accès à la caisse.",
    },
}


@override_settings(ALLOWED_HOSTS=["*"])
class KassaToegangLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["domain", "language_pack"])
        TenantRoutingMiddleware.invalidate_cache()

    def gast(self, taal: str, pad: str) -> str:
        """Pagina vóór het inloggen: de taalcookie bepaalt de taal."""
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response = client.get(pad, HTTP_HOST=HOST)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def controleer(self, pagina: dict[str, list[str]], pad: str) -> None:
        for taal, teksten in pagina.items():
            html = self.gast(taal, pad)
            with self.subTest(taal=taal):
                self.assertIn(f'<html lang="{taal}">', html)
                for tekst in teksten:
                    self.assertIn(tekst, html)
                if taal != "nl":
                    for tekst in pagina["nl"][:4]:
                        self.assertNotIn(tekst, html)

    def test_login_in_vier_talen(self) -> None:
        self.controleer(LOGIN, "/login/")

    def vertrouwd_apparaat(self) -> None:
        user = User.objects.create_user(
            username="kassa_taal", password="kassa-wachtwoord-1"
        )  # noqa: S106
        staff = TenantStaff.objects.create(
            user=user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
            # De kassarechten aan (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT): standaard staan ze uit.
            mag_derving=True,
            mag_kastelling=True,
            mag_dagrapport=True,
        )
        enroll_device(self.tenant, staff.user, PIN_TOKEN, label="Tablet")

    def apparaat(self, taal: str, pad: str) -> str:
        client = Client()
        client.cookies[DEVICE_TOKEN_COOKIE] = PIN_TOKEN
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response = client.get(pad, HTTP_HOST=HOST)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_pincode_ontgrendelen_in_vier_talen(self) -> None:
        self.vertrouwd_apparaat()
        for taal, teksten in PIN_ONTGRENDEL.items():
            html = self.apparaat(taal, "/pin/unlock/")
            with self.subTest(taal=taal):
                self.assertIn(f'<html lang="{taal}">', html)
                for tekst in teksten:
                    self.assertIn(tekst, html)
                if taal != "nl":
                    for tekst in PIN_ONTGRENDEL["nl"]:
                        self.assertNotIn(tekst, html)

    def test_pincode_vergrendeld_in_vier_talen(self) -> None:
        self.vertrouwd_apparaat()
        device = get_active_device(self.tenant, PIN_TOKEN)
        assert device is not None
        device.unlock_locked_until = timezone.now() + timedelta(hours=1)
        device.save(update_fields=["unlock_locked_until"])
        for taal, teksten in PIN_VERGRENDELD.items():
            html = self.apparaat(taal, "/pin/unlock/")
            with self.subTest(taal=taal):
                for tekst in teksten:
                    self.assertIn(tekst, html)
                if taal != "nl":
                    self.assertNotIn(PIN_VERGRENDELD["nl"][0], html)

    def medewerker(self, taal: str) -> User:
        """Nieuwe kassamedewerker met een eigen taalvoorkeur (na inloggen telt die)."""
        user = User.objects.create_user(
            username=f"kassa_{taal}", password="kassa-wachtwoord-1"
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
        return user

    def test_pincode_instellen_in_vier_talen(self) -> None:
        for taal, teksten in PIN_INSTELLEN.items():
            client = Client()
            client.force_login(self.medewerker(taal))
            response = client.get("/pin/set/", HTTP_HOST=HOST)
            self.assertEqual(response.status_code, 200)
            html = response.content.decode()
            with self.subTest(taal=taal):
                self.assertIn(f'<html lang="{taal}">', html)
                for tekst in teksten:
                    self.assertIn(tekst, html)
                if taal != "nl":
                    for tekst in PIN_INSTELLEN["nl"]:
                        self.assertNotIn(tekst, html)

    def test_wachtwoord_instellen_in_vier_talen(self) -> None:
        for taal, teksten in WACHTWOORD_INSTELLEN.items():
            user = self.medewerker(taal)
            uid = urlsafe_base64_encode(force_bytes(user.pk))
            token = default_token_generator.make_token(user)
            client = Client()
            client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
            response = client.get(f"/wachtwoord-instellen/{uid}/{token}/", HTTP_HOST=HOST)
            self.assertEqual(response.status_code, 200)
            html = response.content.decode()
            with self.subTest(taal=taal):
                self.assertIn(f'<html lang="{taal}">', html)
                for tekst in teksten:
                    self.assertIn(tekst, html)
                if taal != "nl":
                    for tekst in WACHTWOORD_INSTELLEN["nl"]:
                        self.assertNotIn(tekst, html)

    def test_wachtwoord_instellen_ongeldige_link_in_vier_talen(self) -> None:
        for taal, tekst in WACHTWOORD_ONGELDIG.items():
            client = Client()
            client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
            response = client.get("/wachtwoord-instellen/fout/fout/", HTTP_HOST=HOST)
            self.assertEqual(response.status_code, 400)
            with self.subTest(taal=taal):
                self.assertIn(tekst, response.content.decode())

    def test_profiel_in_vier_talen(self) -> None:
        for taal, teksten in PROFIEL.items():
            client = Client()
            client.force_login(self.medewerker(taal))
            response = client.get("/profiel/", HTTP_HOST=HOST)
            self.assertEqual(response.status_code, 200)
            html = response.content.decode()
            with self.subTest(taal=taal):
                self.assertIn(f'<html lang="{taal}">', html)
                for tekst in teksten:
                    self.assertIn(tekst, html)
                if taal != "nl":
                    for tekst in PROFIEL["nl"]:
                        self.assertNotIn(tekst, html)

    def controleer_pagina(self, html: str, taal: str, pagina: dict[str, list[str]]) -> None:
        self.assertIn(f'<html lang="{taal}">', html)
        for tekst in pagina[taal]:
            self.assertIn(tekst, html)
        if taal != "nl":
            for tekst in pagina["nl"]:
                self.assertNotIn(tekst, html)

    def test_geen_toegang_in_vier_talen(self) -> None:
        for taal in GEEN_TOEGANG:
            # Een kassamedewerker die iets doet wat alleen de eigenaar mag: de rol-check weigert.
            client = Client()
            client.force_login(self.medewerker(taal))
            response = client.post("/api/tables/plan/", {}, HTTP_HOST=HOST)
            self.assertEqual(response.status_code, 403)
            with self.subTest(taal=taal):
                self.controleer_pagina(response.content.decode(), taal, GEEN_TOEGANG)

    def test_sessie_verlopen_in_vier_talen(self) -> None:
        for taal in SESSIE_VERLOPEN:
            client = Client(enforce_csrf_checks=True)
            client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
            response = client.post("/login/", {"username": "x", "password": "y"}, HTTP_HOST=HOST)
            self.assertEqual(response.status_code, 403)
            with self.subTest(taal=taal):
                self.controleer_pagina(response.content.decode(), taal, SESSIE_VERLOPEN)

    def test_foutmeldingen_pincode_ontgrendelen(self) -> None:
        self.vertrouwd_apparaat()
        for taal, zinnen in MELDINGEN.items():
            for pin, sleutel in (("999999", "pin_fout"), ("12", "pin_formaat")):
                client = Client()
                client.cookies[DEVICE_TOKEN_COOKIE] = PIN_TOKEN
                client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
                response = client.post("/pin/unlock/", {"pin": pin}, HTTP_HOST=HOST)
                with self.subTest(taal=taal, soort=sleutel):
                    self.assertIn(zinnen[sleutel], response.content.decode())
            # Een mislukte poging telt mee; zet de teller terug voor de volgende taal.
            device = get_active_device(self.tenant, PIN_TOKEN)
            assert device is not None
            device.failed_unlock_attempts = 0
            device.save(update_fields=["failed_unlock_attempts"])

    def test_foutmeldingen_pincode_instellen(self) -> None:
        for taal, zinnen in MELDINGEN.items():
            client = Client()
            client.force_login(self.medewerker(taal))
            gevallen = (
                ({"pin": "123456", "pin_herhaling": "654321"}, "ongelijk"),
                ({"pin": "", "pin_herhaling": ""}, "leeg"),
                ({"pin": "12", "pin_herhaling": "12"}, "kort"),
            )
            for data, sleutel in gevallen:
                response = client.post("/pin/set/", data, HTTP_HOST=HOST)
                with self.subTest(taal=taal, soort=sleutel):
                    self.assertIn(zinnen[sleutel], response.content.decode())

    def test_login_account_zonder_kassa_in_vier_talen(self) -> None:
        User.objects.create_user(username="klant", password="klant-wachtwoord-1")  # noqa: S106
        for taal, zinnen in MELDINGEN.items():
            client = Client()
            client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
            response = client.post(
                "/login/",
                {"username": "klant", "password": "klant-wachtwoord-1"},
                HTTP_HOST=HOST,
            )
            with self.subTest(taal=taal):
                self.assertIn(zinnen["login"], response.content.decode())

    def test_profiel_opgeslagen_in_vier_talen(self) -> None:
        for taal, zinnen in MELDINGEN.items():
            client = Client()
            client.force_login(self.medewerker(taal))
            response = client.post(
                "/profiel/", {"first_name": f"Anna{taal}"}, HTTP_HOST=HOST, follow=True
            )
            with self.subTest(taal=taal):
                self.assertIn(zinnen["naam"], response.content.decode())

    def test_geen_toegang_standaardmelding_in_vier_talen(self) -> None:
        for taal, zinnen in MELDINGEN.items():
            request = RequestFactory().get("/")
            request.user = self.medewerker(taal)
            request.tenant = self.tenant  # type: ignore[attr-defined]
            request.LANGUAGE_CODE = taal
            with self.subTest(taal=taal), translation.override(taal):
                response = permission_denied(request, PermissionDenied())
                self.assertEqual(response.status_code, 403)
                self.assertIn(zinnen["kassa"], " ".join(response.content.decode().split()))
