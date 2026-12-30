"""Tweestapsverificatie en herstelcode bij het inloggen in vier talen (tekstbatch BO01T002)."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.urls import reverse
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

from core.models import TenantStaff
from core.test_base import MadeFlowTestCase

VERIFY = {
    "nl": (
        "<title> Tweestapsverificatie - ",
        "Vertrouw dit apparaat 30 dagen",
        ">Verifiëren</button>",
    ),
    "en": (
        '<html lang="en">',
        "<title> Two-step verification - ",
        "Enter the 6-digit code from your authenticator app.",
        "Trust this device for 30 days",
        ">Verify</button>",
        "Code not working, or lost?",
        'Lost your phone or code? <a href="/account/2fa/herstelcode/">Use a recovery code</a>',
    ),
    "de": ("Zweistufige Verifizierung", ">Bestätigen</button>", "Handy oder Code verloren?"),
    "fr": ("Vérification en deux étapes", ">Vérifier</button>", "Téléphone ou code perdu ?"),
}
HERSTEL = {
    "nl": ("Geen telefoon bij de hand?", ">Terug naar de code-invoer</a>"),
    "en": (">Recovery code</label>", "No phone to hand?", ">Log in</button>"),
    "de": (">Wiederherstellungscode</label>", ">Zurück zur Code-Eingabe</a>"),
    "fr": (">Code de récupération</label>", ">Se connecter</button>"),
}


@override_settings(TOTP_ENFORCEMENT_ENABLED=True)
class TotpLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)

    def html(self, name: str, language: str) -> str:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            language_preference=language
        )
        response = self.client.get(reverse(name))
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())

    def test_code_invoer_in_vier_talen(self) -> None:
        for taal, regels in VERIFY.items():
            html = self.html("totp-verify", taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for nl in ("Tweestapsverificatie", "Verifiëren", "herstelcode</a>", "zet 'm op"):
                    self.assertNotIn(nl, html)

    def test_herstelcode_in_vier_talen(self) -> None:
        for taal, regels in HERSTEL.items():
            html = self.html("totp-recovery-login", taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                self.assertNotIn("Herstelcode", html)
                self.assertNotIn("code-invoer", html)


INSTELLEN = {
    "nl": (
        "Beveilig je account",
        ">Inschakelen</button>",
        "Met een tweede stap kan niemand inloggen met alleen je wachtwoord.",
        "Open een Authenticator-app op je telefoon.",
        ">Open je app direct</a>",
        "<summary>Lukt scannen niet?</summary>",
    ),
    "en": (
        "<title> Set up two-step verification - ",
        "Secure your account",
        'alt="QR code for your authenticator app"',
        ">Turn on</button>",
        "With a second step, nobody can log in with just your password.",
        "Open an authenticator app on your phone.",
        'Choose <strong>"add a code"</strong> and scan the QR code, or tap "Open your app directly".',
        "Enter the <strong>6-digit code</strong> shown in the app.",
        ">Open your app directly</a>",
        "<summary>No app yet?</summary>",
        "Enter this key in your app by hand:",
    ),
    "de": (
        "Schütze dein Konto",
        ">Aktivieren</button>",
        "Mit einem zweiten Schritt kann sich niemand nur mit deinem Passwort anmelden.",
        "Öffne eine Authenticator-App auf deinem Handy.",
        "<summary>Noch keine App?</summary>",
    ),
    "fr": (
        "Sécurisez votre compte",
        ">Activer</button>",
        "Avec une deuxième étape, personne ne peut se connecter avec votre seul mot de passe.",
        "Ouvrez une application d’authentification sur votre téléphone.",
        "<summary>Le scan ne fonctionne pas ?</summary>",
    ),
}
# De reden en de drie stappen staan in beeld zonder iets open te klappen (NL-15).
ZICHTBAAR = {
    "nl": ("kan niemand inloggen", "op je telefoon.", "en scan de QR-code", "in die de app toont."),
    "en": ("nobody can log in", "on your phone.", "and scan the QR code", "shown in the app."),
    "de": ("kann sich niemand", "auf deinem Handy.", "und scanne den QR-Code", "die App anzeigt."),
    "fr": (
        "personne ne peut",
        "sur votre téléphone.",
        "et scannez le code QR",
        "par l’application.",
    ),
}
CODES = {
    "nl": ("Bewaar je herstelcodes", "Ik heb ze bewaard, doorgaan</button>"),
    "en": ("Save your recovery codes", "Each code works once.", "Download as a file (.txt)</a>"),
    "de": (
        "Bewahre deine Wiederherstellungscodes auf",
        "Ich habe sie gespeichert, weiter</button>",
    ),
    "fr": ("Conservez vos codes de récupération", "Je les ai conservés, continuer</button>"),
}


@override_settings(TOTP_ENFORCEMENT_ENABLED=True)
class TotpInstellenLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()

    def test_instellen_en_herstelcodes_in_vier_talen(self) -> None:
        for taal in ("nl", "en", "de", "fr"):
            user = User.objects.create_user(
                username=f"nieuw_{taal}", password="testpass"
            )  # noqa: S106
            TenantStaff.objects.create(
                user=user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER, language_preference=taal
            )
            client = Client()
            client.force_login(user)
            html = " ".join(client.get(reverse("totp-enroll")).content.decode().split())
            for regel in INSTELLEN[taal]:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            for regel in ZICHTBAAR[taal]:
                with self.subTest(taal=taal, zichtbaar=regel):
                    self.assertLess(html.index(regel), html.index("<details"))
            self.assertNotIn('placeholder="123456"', html)
            device = TOTPDevice.objects.get(user=user, confirmed=False)
            code = str(totp(device.bin_key, step=device.step, t0=device.t0, digits=device.digits))
            response = client.post(reverse("totp-enroll"), {"code": code.zfill(device.digits)})
            codes = " ".join(response.content.decode().split())
            for regel in CODES[taal]:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, codes)
            if taal != "nl":
                self.assertNotIn("Beveilig je account", html)
                self.assertNotIn("Nog geen app?", html)
                self.assertNotIn("Open je app direct", html)
                self.assertNotIn("herstelcodes", codes.replace("herstelcodes.txt", ""))
