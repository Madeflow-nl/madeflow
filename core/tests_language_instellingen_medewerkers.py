"""Instellingen, tabblad Medewerkers in vier talen (BO08T015 e.v.).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling en de Nederlandse
tekst is er weg. Namen en e-mailadressen van medewerkers blijven zoals ingevoerd.
"""

from __future__ import annotations

import re

from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import TenantStaff
from orders.tests_language_hulp import BestellingTaalTestCase

TABBLAD = {
    "nl": (
        "+ Medewerker uitnodigen",
        ">Medewerker uitnodigen<",
        ">Uitnodigen<",
        "Rol wijzigen",
        "Nieuwe wachtwoord-link sturen",
        "Uitnodiging opnieuw sturen",
        "Pincode resetten",
        "Nog niet ingelogd",
        "Laatst ingelogd:",
        ">Kassa</option>",
        ">Medewerker</option>",
        ">Productie</option>",
        ">Eigenaar</option>",
    ),
    "en": (
        "+ Invite staff member",
        ">Invite staff member<",
        ">Invite<",
        "Change role",
        "Send new password link",
        "Resend invitation",
        "Reset PIN code",
        "Not logged in yet",
        "Last logged in:",
        ">Cashier</option>",
        ">Staff member</option>",
        ">Production</option>",
        ">Owner</option>",
    ),
    "de": (
        "+ Mitarbeiter/in einladen",
        ">Mitarbeiter/in einladen<",
        ">Einladen<",
        "Rolle ändern",
        "Neuen Passwort-Link senden",
        "Einladung erneut senden",
        "PIN-Code zurücksetzen",
        "Noch nicht angemeldet",
        "Zuletzt angemeldet:",
        ">Kassierer/in</option>",
        ">Mitarbeiter/in</option>",
        ">Produktion</option>",
        ">Inhaber/in</option>",
    ),
    "fr": (
        "+ Inviter un membre du personnel",
        ">Inviter un membre du personnel<",
        ">Inviter<",
        "Modifier le rôle",
        "Envoyer un nouveau lien de mot de passe",
        "Renvoyer l’invitation",
        "Réinitialiser le code PIN",
        "Pas encore connecté",
        "Dernière connexion :",
        ">Caissier(ère)</option>",
        ">Membre du personnel</option>",
        ">Production</option>",
        ">Propriétaire</option>",
    ),
}


MELDINGEN = {
    "nl": {
        "rol": "Rol gewijzigd naar Eigenaar.",
        "weg": "Medewerker niet gevonden.",
        "uit": "Jan is gedeactiveerd.",
        "pin": "Pincode van pin-collega gewist. De medewerker logt nu weer met wachtwoord in.",
        "laatste": "Je kunt de laatste eigenaar niet degraderen. Wijs eerst een andere eigenaar aan.",
    },
    "en": {
        "rol": "Role changed to Owner.",
        "weg": "Staff member not found.",
        "uit": "Jan has been deactivated.",
        "pin": "PIN code of pin-collega cleared. The staff member now logs in with a password again.",
        "laatste": "You cannot demote the last owner. Assign another owner first.",
    },
    "de": {
        "rol": "Rolle auf Inhaber/in geändert.",
        "weg": "Mitarbeiter/in nicht gefunden.",
        "uit": "Jan wurde deaktiviert.",
        "pin": "Der PIN-Code von pin-collega wurde gelöscht. Die Person meldet sich jetzt wieder mit Passwort an.",
        "laatste": "Du kannst den/die letzte/n Inhaber/in nicht herabstufen. Lege zuerst eine/n andere/n Inhaber/in fest.",
    },
    "fr": {
        "rol": "Rôle modifié en Propriétaire.",
        "weg": "Membre du personnel introuvable.",
        "uit": "Jan a été désactivé(e).",
        "pin": "Le code PIN de pin-collega a été supprimé. Le membre du personnel se connecte de nouveau avec son mot de passe.",
        "laatste": "Vous ne pouvez pas rétrograder le dernier propriétaire. Désignez d’abord un autre propriétaire.",
    },
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenMedewerkersTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        gast = User.objects.create_user(
            username="nieuwe-collega", email="collega@example.com", password="x", first_name="Jan"
        )
        TenantStaff.objects.create(
            user=gast, tenant=self.tenant, role=TenantStaff.ROLE_BAKER, accepted_at=None
        )
        ouder = User.objects.create_user(
            username="oude-collega", email="oud@example.com", password="x"
        )
        TenantStaff.objects.create(
            user=ouder,
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
            accepted_at=timezone.now(),
            login_type="pin",
        )
        self.url = reverse("core:settings_tab", kwargs={"tab": "medewerkers"})

    def test_tabblad_per_taal(self) -> None:
        for taal, teksten in TABBLAD.items():
            html = re.sub(r"<!--.*?-->", "", self.pagina(taal, self.url), flags=re.S)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            self.assertIn("collega@example.com", html, taal)
            if taal != "nl":
                for nl in TABBLAD["nl"]:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_rolnamen_in_andere_modules_blijven_nederlands(self) -> None:
        staff = TenantStaff.objects.get(user__username="nieuwe-collega")
        self.assertEqual(staff.get_role_display(), "Productie")

    @staticmethod
    def _toast(html: str) -> str:
        return html.replace("\\u002D", "-").replace("\\u0027", "'")

    def _post(self, taal: str, **data: str) -> str:
        antwoord = self.client_voor(taal).post(self.url, data, follow=True)
        return self._toast(antwoord.content.decode())

    def test_meldingen_per_taal(self) -> None:
        for taal, verwacht in MELDINGEN.items():
            collega = User.objects.create_user(username=f"wissel-{taal}", password="x")
            staff = TenantStaff.objects.create(
                user=collega, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
            )
            html = self._post(taal, action="change_role", staff_id=str(staff.pk), role="owner")
            self.assertIn(verwacht["rol"], html, taal)
            html = self._post(taal, action="resend", staff_id="999999")
            self.assertIn(verwacht["weg"], html, taal)
            jan = User.objects.create_user(username=f"jan-{taal}", first_name="Jan", password="x")
            kandidaat = TenantStaff.objects.create(
                user=jan, tenant=self.tenant, role=TenantStaff.ROLE_BAKER
            )
            html = self._post(taal, action="deactivate", staff_id=str(kandidaat.pk))
            self.assertIn(verwacht["uit"], html, taal)
            pin = User.objects.create_user(username="pin-collega-" + taal, password="x")
            pin_staff = TenantStaff.objects.create(
                user=pin, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER, login_type="pin"
            )
            html = self._post(taal, action="reset_pin", staff_id=str(pin_staff.pk))
            self.assertIn(verwacht["pin"].replace("pin-collega", pin.get_username()), html, taal)

    def test_laatste_eigenaar_per_taal(self) -> None:
        for taal in MELDINGEN:
            self.client_voor(taal)
        eigenaars = TenantStaff.objects.filter(tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        for taal, verwacht in MELDINGEN.items():
            eigenaars.update(is_active=True)
            doel = eigenaars.get(user__username=f"bestelling_{taal}_owner")
            eigenaars.exclude(pk=doel.pk).update(is_active=False)
            html = self._post(taal, action="change_role", staff_id=str(doel.pk), role="baker")
            self.assertIn(verwacht["laatste"], html, taal)
