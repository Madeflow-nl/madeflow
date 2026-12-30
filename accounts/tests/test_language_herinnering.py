"""Herinnering aanzetten en uitschrijven in de paginataal (COMMIT_29T013).

Titel, kop en uitleg uit de catalogus; de weekdag komt uit Djangos eigen weekdagnamen in de
actieve taal (NL "donderdag", DE "Donnerstag", FR "jeudi"), zodat de zin heel blijft. NL
woordelijk gelijk.
"""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings

from accounts.models import CustomerAccount
from core.models import Tenant
from core.test_utils import delete_all_tenants
from customers.models import Customer
from products.models import PriceCategory

AAN = {
    "nl": (
        "Herinnering — Bakkerij",
        "Herinnering ingesteld",
        "Je ontvangt vanaf nu elke donderdag een herinnering zodat je nooit meer vergeet te bestellen!",
        ">Herinnering uitschakelen</a>",
        ">Naar de webshop</a>",
    ),
    "en": (
        "Reminder — Bakkerij",
        "Reminder set",
        "a reminder every Thursday so you never forget",
        ">Turn off reminder</a>",
        ">To the webshop</a>",
    ),
    "de": ("Erinnerung eingerichtet", "Ab jetzt bekommst du jeden Donnerstag eine Erinnerung"),
    "fr": ("Rappel activé", "vous recevez un rappel chaque jeudi pour ne plus jamais oublier"),
}
AL_AAN = {
    "nl": ("Herinnering staat al aan", "Je ontvangt elke donderdag een herinnering."),
    "en": ("Reminder is already on", "You receive a reminder every Thursday."),
    "de": ("Erinnerung ist schon aktiv", "Du bekommst jeden Donnerstag eine Erinnerung."),
    "fr": ("Le rappel est déjà activé", "Vous recevez un rappel chaque jeudi."),
}
UIT = {
    "nl": (
        "Herinnering uitgeschakeld — Bakkerij",
        "Je ontvangt geen bestelherinneringen meer van Bakkerij.",
        "Link ongeldig",
        "Deze afmeldlink is niet meer geldig. Mogelijk ben je al uitgeschreven.",
    ),
    "en": (
        "Reminder turned off — Bakkerij",
        "You will no longer receive order reminders from Bakkerij.",
        "Invalid link",
        "This unsubscribe link is no longer valid.",
    ),
    "de": ("Erinnerung ausgeschaltet", "Ungültiger Link", "Vielleicht bist du schon abgemeldet."),
    "fr": ("Rappel désactivé", "Lien non valide", "Vous êtes peut-être déjà désinscrit."),
}
ONGELDIG = {
    "nl": "Deze link is niet meer geldig of het account is niet gevonden.",
    "en": "This link is no longer valid or the account was not found.",
    "de": "Dieser Link ist nicht mehr gültig oder das Konto wurde nicht gefunden.",
    "fr": "Ce lien n’est plus valide ou le compte est introuvable.",
}
NUL = "00000000-0000-0000-0000-000000000000"


@override_settings(ALLOWED_HOSTS=["*"])
class HerinneringTalenTests(TestCase):
    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            name="Bakkerij",
            slug="bakkerij",
            domain="bakkerij.nl",
            language_pack="nl_en_de_fr",
        )
        cache.clear()
        PriceCategory.objects.create(tenant=self.tenant, name="Retail", slug="retail")
        klant = Customer.objects.create(tenant=self.tenant, name="Jan", email="jan@example.com")
        user = User.objects.create_user(username="jan@example.com", email="jan@example.com")
        self.account = CustomerAccount.objects.create(user=user, customer=klant, tenant=self.tenant)

    def html(self, taal: str, url: str) -> str:
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response = self.client.get(url, HTTP_HOST="bakkerij.nl")
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split()).replace(" ", " ")

    def controleer(self, taal: str, html: str, teksten: tuple[str, ...]) -> None:
        for tekst in teksten:
            with self.subTest(taal=taal, tekst=tekst):
                self.assertIn(tekst, html)

    def test_aanzetten_al_aan_en_ongeldig(self) -> None:
        for taal in AAN:
            CustomerAccount.objects.filter(pk=self.account.pk).update(reminder_days=[])
            url = f"/account/herinnering/activeer/{self.account.reminder_unsubscribe_token}/?dag=3"
            self.controleer(taal, self.html(taal, url), AAN[taal])
            self.controleer(taal, self.html(taal, url), AL_AAN[taal])
            ongeldig = self.html(taal, f"/account/herinnering/activeer/{NUL}/")
            self.controleer(taal, ongeldig, (ONGELDIG[taal],))

    def test_uitschrijven_en_ongeldig(self) -> None:
        for taal in UIT:
            self.account.refresh_from_db()
            token = self.account.reminder_unsubscribe_token
            gelukt = self.html(taal, f"/account/herinnering/uitschrijven/{token}/")
            mislukt = self.html(taal, f"/account/herinnering/uitschrijven/{NUL}/")
            self.controleer(taal, gelukt + mislukt, UIT[taal])
