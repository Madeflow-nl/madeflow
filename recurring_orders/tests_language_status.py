"""Acties van de vaste bestellingen in de backoffice (BO04T078)."""

from __future__ import annotations

from django.utils import timezone

from customers.models import Customer
from payments.models import DirectDebitMandate
from recurring_orders.tests_language_hulp import HerhalingTaalTestCase

ACTIES = {
    "nl": (">Wijzigen<", ">Pauzeren<", ">Aanvraag intrekken<", ">Mail opnieuw sturen<"),
    "en": (">Edit<", ">Pause<", ">Withdraw request<", ">Resend email<"),
    "de": (">Bearbeiten<", ">Pausieren<", ">Anfrage zurückziehen<", ">E-Mail erneut senden<"),
    "fr": (">Modifier<", ">Mettre en pause<", ">Retirer la demande<", ">Renvoyer l’e-mail<"),
}


class StatusTaalTests(HerhalingTaalTestCase):
    def test_acties_per_taal(self) -> None:
        wachtend = self.maak_schedule(
            Customer.objects.create(tenant=self.tenant, name="Wachtklant")
        )
        wachtend.is_active = False
        wachtend.awaiting_confirmation = True
        wachtend.save(update_fields=["is_active", "awaiting_confirmation"])
        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=wachtend.customer,
            schedule=wachtend,
            status=DirectDebitMandate.STATUS_PENDING,
            invite_sent_at=timezone.now(),
        )
        for taal, regels in ACTIES.items():
            html = self.pagina(taal, "/herhalingen/")
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ACTIES["nl"]:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


MACHTIGING = {
    "nl": ("Machtiging actief", "Incasso mislukt"),
    "en": ("Mandate active", "Direct debit failed"),
    "de": ("Mandat aktiv", "Lastschrift fehlgeschlagen"),
    "fr": ("Mandat actif", "Prélèvement échoué"),
}


class MachtigingTaalTests(HerhalingTaalTestCase):
    def test_machtigingslabels_per_taal(self) -> None:
        andere = Customer.objects.create(tenant=self.tenant, name="Incassoklant")
        self.maak_schedule(andere)
        for klant, status in ((self.customer, "valid"), (andere, "failed")):
            DirectDebitMandate.objects.create(
                tenant=self.tenant,
                customer=klant,
                status=status,
                last_failure_at=timezone.now(),
            )
        for taal, labels in MACHTIGING.items():
            html = self.pagina(taal, "/herhalingen/")
            for label in labels:
                with self.subTest(taal=taal, label=label):
                    self.assertIn(f">{label}<", html)
            if taal != "nl":
                self.assertNotIn("Machtiging actief", html)
