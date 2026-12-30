"""Wijzigingshistorie en mailcorrespondentie van de bestelling in vier talen (BO04T030, BO04T031)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.utils import translation

from orders.templatetags.order_tags import audit_description

AUDIT = {
    "nl": "Afhaaldatum: 05-06-2026 → 08-06-2026",
    "en": "Collection date: 05-06-2026 → 08-06-2026",
    "de": "Abholdatum: 05-06-2026 → 08-06-2026",
    "fr": "Date de retrait : 05-06-2026 → 08-06-2026",
}
SLOT = {
    "nl": "Tijdsblok: 09:00 → geen (vol blok overschreven)",
    "en": "Time slot: 09:00 → none (full slot overridden)",
    "de": "Zeitfenster: 09:00 → keine (volles Zeitfenster überschrieben)",
    "fr": "Créneau horaire : 09:00 → aucun (créneau complet forcé)",
}
MAIL = {
    "nl": ("2 berichten", "Bezorgd", "Mislukt", "Opnieuw versturen"),
    "en": ("2 messages", "Delivered", "Failed", "Send again"),
    "de": ("2 Nachrichten", "Zugestellt", "Fehlgeschlagen", "Erneut senden"),
    "fr": ("2 messages", "Distribué", "Échec", "Renvoyer"),
}


class AuditEnMailTaalTests(SimpleTestCase):
    def test_audit_omschrijving_per_taal(self) -> None:
        datum = SimpleNamespace(
            action="pickup_date_changed",
            field_changes={"pickup_date": {"old": "2026-06-05", "new": "2026-06-08"}},
        )
        slot = SimpleNamespace(
            action="pickup_slot_changed",
            field_changes={"pickup_time_start": {"old": "09:00", "new": ""}, "forced": True},
        )
        for taal in AUDIT:
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(audit_description(datum), AUDIT[taal])
                self.assertEqual(audit_description(slot), SLOT[taal])

    def test_mailcorrespondentie_per_taal(self) -> None:
        logs = [
            SimpleNamespace(
                is_delivered=True,
                is_failure=False,
                email_type="Bevestiging",
                recipient="a@b.nl",
                error="",
                timestamp=None,
                resend_kind="order",
                email_type_key="order_confirmation",
                invoice_id=None,
            ),
            SimpleNamespace(
                is_delivered=False,
                is_failure=True,
                email_type="Klaar",
                recipient="a@b.nl",
                error="",
                timestamp=None,
                resend_kind="",
                email_type_key="",
                invoice_id=None,
            ),
        ]
        context = {
            "email_delivery_logs": logs,
            "dead_letter_emails": [],
            "order": SimpleNamespace(pk=1),
            "staff_level": 40,
        }
        for taal, regels in MAIL.items():
            with translation.override(taal):
                html = " ".join(
                    render_to_string("orders/detail/_tab_communicatie.html", context).split()
                )
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                self.assertNotIn("Opnieuw versturen", html)


HERROEPING = {
    "nl": (
        "Herroeping",
        "hele bestelling",
        "vóór verzending",
        "Haal 2x Brood uit de bestelling en betaal € 7,00 terug.",
        "Verwerkt",
    ),
    "en": (
        "Withdrawal",
        "whole order",
        "before shipping",
        "Remove 2x Brood from the order and refund €7.00.",
        "Processed",
    ),
    "de": (
        "Widerruf",
        "ganze Bestellung",
        "vor dem Versand",
        "Entferne 2x Brood aus der Bestellung und erstatte 7,00 € zurück.",
        "Bearbeitet",
    ),
    "fr": (
        "Rétractation",
        "commande entière",
        "avant l’expédition",
        "Retirez 2x Brood de la commande et remboursez 7,00 €.",
        "Traité",
    ),
}


class HerroepingKaartTaalTests(SimpleTestCase):
    def test_herroepingskaart_per_taal(self) -> None:
        h = SimpleNamespace(
            verwerkt_op=None,
            voor_verzending=True,
            hele_bestelling=True,
            naam="Piet",
            email="p@example.com",
            toelichting="",
            retour=None,
            bevestiging_verstuurd_op=None,
            pk=1,
            get_bron_display="webformulier",
        )
        item = {
            "herroeping": h,
            "ontvangen": "nu",
            "deel_instructie": True,
            "geld_binnen": True,
            "regels": [SimpleNamespace(aantal=2, naam="Brood", bedrag=7)],
            "kan_annuleren": False,
            "verwerkt_tekst": "",
        }
        context = {"herroepingen": [item], "staff_level": 40, "order": SimpleNamespace(pk=1)}
        for taal, regels in HERROEPING.items():
            with translation.override(taal):
                html = " ".join(render_to_string("orders/detail/_herroeping.html", context).split())
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
        # Boven 999 euro via het filter `bedrag` (NL-13a): nl met duizendpunt.
        item["regels"] = [SimpleNamespace(aantal=2, naam="Brood", bedrag="1128.55")]
        for taal, tekst in {"nl": "betaal € 1.128,55 terug.", "en": "refund €1,128.55."}.items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertIn(
                    tekst,
                    " ".join(render_to_string("orders/detail/_herroeping.html", context).split()),
                )


ZENDING = {
    "nl": (
        "Er mist een deel van het adres.",
        "Straat",
        "Adres opslaan",
        "Label en pakbon printen",
        "geen adresregel",
    ),
    "en": (
        "Part of the address is missing.",
        "Street",
        "Save address",
        "Print label and packing slip",
        "no address line",
    ),
    "de": (
        "Ein Teil der Adresse fehlt.",
        "Straße",
        "Adresse speichern",
        "Etikett und Lieferschein drucken",
        "keine Adresszeile",
    ),
    "fr": (
        "Une partie de l’adresse est manquante.",
        "Rue",
        "Enregistrer l’adresse",
        "Imprimer l’étiquette et le bon de livraison",
        "aucune ligne d’adresse",
    ),
}


class ZendingKaartTaalTests(SimpleTestCase):
    def test_zendingkaart_per_taal(self) -> None:
        stap = SimpleNamespace(stap="adres", acties=["adres", "printen"], fout="", track_url="")
        blok = SimpleNamespace(
            stap=stap, regels=[], chip="", chip_form=None, overige=[], gekoppeld=True, zending=None
        )
        order = SimpleNamespace(
            pk=1,
            get_shipping_method_display="Pakket",
            shipping_address_1="",
            shipping_postcode="1234AB",
            shipping_city="Dorp",
            shipping_street="",
            shipping_house_number="",
            shipping_house_number_suffix="",
        )
        request = SimpleNamespace(get_full_path="/x/")
        context = {"zending_blok": blok, "order": order, "staff_level": 40, "request": request}
        for taal, regels in ZENDING.items():
            with translation.override(taal):
                html = " ".join(render_to_string("orders/detail/_zending.html", context).split())
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)


RETOUR = {
    "nl": (
        "Gratis retour sturen",
        "Label opnieuw aanvragen",
        "Retour ontvangen en terugbetalen",
        "aangemeld 5 juni",
    ),
    "en": (
        "Send free return",
        "Request label again",
        "Receive return and refund",
        "registered 5 June",
    ),
    "de": (
        "Kostenlose Retoure senden",
        "Etikett erneut anfordern",
        "Retoure entgegennehmen und erstatten",
        "angemeldet am 5 Juni",
    ),
    "fr": (
        "Envoyer un retour gratuit",
        "Redemander l’étiquette",
        "Réceptionner le retour et rembourser",
        "enregistré le 5 juin",
    ),
}


class RetourKaartTaalTests(SimpleTestCase):
    def test_retourkaart_per_taal(self) -> None:
        regel = SimpleNamespace(
            pk=1, aantal=2, orderregel=SimpleNamespace(product=SimpleNamespace(name="Brood"))
        )
        retour = SimpleNamespace(
            pk=1,
            get_status_display="Aangemeld",
            aangemeld_op=date(2026, 6, 5),
            gratis=False,
            zending=None,
            reden="",
            status="aangemeld",
            creditfactuur=None,
        )
        item = {"retour": retour, "label_opnieuw": True, "form": SimpleNamespace(regels=[regel])}
        context = {
            "retourcode_mogelijk": True,
            "retouren": [item],
            "staff_level": 40,
            "order": SimpleNamespace(pk=1),
        }
        for taal, regels in RETOUR.items():
            with translation.override(taal):
                html = " ".join(render_to_string("orders/detail/_retour.html", context).split())
            for regel_tekst in regels:
                with self.subTest(taal=taal, regel=regel_tekst):
                    self.assertIn(regel_tekst, html)
