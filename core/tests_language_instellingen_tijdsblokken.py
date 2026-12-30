"""Instellingen, tabblad Tijdsblokken voor afhaal in vier talen (BO08T085 e.v.).

Alleen weergavetekst: de berekening van de bezetting en de opgeslagen blokken zijn niet geraakt.
"""

from __future__ import annotations

import re
from datetime import time
from html import unescape

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from core.test_base import FrozenTimeMixin
from orders.models import Order, PickupLocation, PickupSlot
from orders.services.slot_warnings import config_warnings
from orders.tests_language_hulp import BestellingTaalTestCase

TALEN = ("nl", "en", "de", "fr")

TEKSTEN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Tijdsblokken-functie<",
        ">Standaardinstellingen<",
        ">Max. orders per blok<",
        ">10 minuten (vast).<",
        ">Hold-tijd in checkout<",
        ">Tijdsblokken aan<",
        ">Tijdsblokken aan voor deze locatie<",
        ">Capaciteit<",
        "Effectief: 2 per blok (afwijkend). Leeg = erven van standaard (4).",
        "Effectief: 4 per blok (geërfd van standaard). Leeg = erven van standaard (4).",
        "Uit voor deze locatie. Klanten kiezen hier alleen een datum.",
        "Genereer blokken uit openingstijden",
        ">Bloklengte<",
        ">30 min<",
        "Vul mijn week alvast in (60 min uit openingstijden)",
        "Er staan al blokken. Vervangen?",
        "Maandag heeft al blokken. Vervangen?",
        "Dit tijdsblok verwijderen? Bestaande bestellingen behouden hun gekozen tijd.",
        ">Gesloten<",
        ">Gesloten - geen blokken op deze dag.<",
        ">Nog geen blokken",
        ">+ blok<",
        ">Neem over van",
        ">Dinsdag<",
        ">Zo kiest je klant straks<",
        'title="Vol, klant kan dit blok niet kiezen"',
        'title="Nog plek"',
        ">nog plek<",
        ">vol<",
        'placeholder="cap."',
        "Let op: Open op zondag maar nog geen blokken ingesteld.",
        "Let op: Blok 08:00-09:30 op maandag valt buiten de openingstijden (09:00-12:00).",
    ),
    "en": (
        ">Time slots feature<",
        ">Default settings<",
        ">Max. orders per slot<",
        ">10 minutes (fixed).<",
        ">Hold time at checkout<",
        ">Time slots on<",
        ">Time slots on for this location<",
        ">Capacity<",
        "Effective: 2 per slot (overridden). Empty = inherit from default (4).",
        "Effective: 4 per slot (inherited from default). Empty = inherit from default (4).",
        "Off for this location. Customers only pick a date here.",
        "Generate slots from opening hours",
        ">Slot length<",
        ">30 min<",
        "Fill in my week for me (60 min, from opening hours)",
        "There are already slots. Replace them?",
        "Monday already has slots. Replace them?",
        "Delete this time slot? Existing orders keep the time they chose.",
        ">Closed<",
        ">Closed - no slots on this day.<",
        ">No slots yet",
        ">+ slot<",
        ">Copy from",
        ">Tuesday<",
        ">How your customer will choose<",
        'title="Full, customer cannot choose this slot"',
        'title="Space left"',
        ">space left<",
        ">full<",
        'placeholder="cap."',
        "Note: Open on Sunday but no slots set up yet.",
        "Note: Slot 08:00-09:30 on Monday falls outside the opening hours (09:00-12:00).",
    ),
    "de": (
        ">Zeitfenster-Funktion<",
        ">Standardeinstellungen<",
        ">Max. Bestellungen pro Zeitfenster<",
        ">10 Minuten (fest).<",
        ">Reservierungsdauer im Checkout<",
        ">Zeitfenster ein<",
        ">Zeitfenster für diesen Standort ein<",
        ">Kapazität<",
        "Wirksam: 2 pro Zeitfenster (abweichend). Leer = vom Standard übernehmen (4).",
        "Wirksam: 4 pro Zeitfenster (vom Standard übernommen). Leer = vom Standard übernehmen (4).",
        "Für diesen Standort aus. Kunden wählen hier nur ein Datum.",
        "Zeitfenster aus Öffnungszeiten erzeugen",
        ">Länge der Zeitfenster<",
        ">30 Min.<",
        "Meine Woche schon einmal ausfüllen (60 Min. aus den Öffnungszeiten)",
        "Es sind bereits Zeitfenster vorhanden. Ersetzen?",
        "Montag hat bereits Zeitfenster. Ersetzen?",
        "Dieses Zeitfenster löschen? Bestehende Bestellungen behalten ihre gewählte Zeit.",
        ">Geschlossen<",
        ">Geschlossen - keine Zeitfenster an diesem Tag.<",
        ">Noch keine Zeitfenster",
        ">+ Zeitfenster<",
        ">Übernehmen von",
        ">Dienstag<",
        ">So wählt dein Kunde später<",
        'title="Voll, Kunde kann dieses Zeitfenster nicht wählen"',
        'title="Noch Platz"',
        ">noch Platz<",
        ">voll<",
        'placeholder="Kap."',
        "Achtung: Am Sonntag geöffnet, aber noch keine Zeitfenster eingerichtet.",
        "Achtung: Das Zeitfenster 08:00-09:30 am Montag liegt außerhalb der Öffnungszeiten (09:00-12:00).",
    ),
    "fr": (
        ">Fonction créneaux horaires<",
        ">Paramètres par défaut<",
        ">Nb max. de commandes par créneau<",
        ">10 minutes (fixes).<",
        ">Durée de réservation au paiement<",
        ">Créneaux horaires activés<",
        ">Créneaux horaires activés pour ce lieu<",
        ">Capacité<",
        "Effectif : 2 par créneau (modifié). Vide = hériter de la valeur par défaut (4).",
        "Effectif : 4 par créneau (hérité de la valeur par défaut). Vide = hériter de la valeur par défaut (4).",
        "Désactivés pour ce lieu. Les clients choisissent ici uniquement une date.",
        "Générer les créneaux à partir des horaires",
        ">Durée des créneaux<",
        ">30 min<",
        "Remplir ma semaine à l’avance (60 min, selon les horaires)",
        "Il y a déjà des créneaux. Les remplacer ?",
        "Lundi a déjà des créneaux. Les remplacer ?",
        "Supprimer ce créneau horaire ? Les commandes existantes conservent l’heure choisie.",
        ">Fermé<",
        ">Fermé - aucun créneau ce jour-là.<",
        ">Aucun créneau pour l’instant",
        ">+ créneau<",
        ">Copier depuis",
        ">Mardi<",
        ">Voici comment votre client choisira<",
        'title="Complet, le client ne peut pas choisir ce créneau"',
        'title="Encore de la place"',
        ">encore de la place<",
        ">complet<",
        'placeholder="cap."',
        "Attention : Ouvert le dimanche, mais aucun créneau n’est encore défini.",
        "Attention : Le créneau 08:00-09:30 du lundi sort des horaires d’ouverture (09:00-12:00).",
    ),
}

# Teksten die in de andere talen gelijk kunnen zijn aan het Nederlands.
GELIJK = {">30 min<", 'placeholder="cap."', ">Capaciteit<"}

MELDINGEN: dict[str, tuple[str, ...]] = {
    "nl": (
        "Onbekende actie.",
        "Locatie niet gevonden.",
        "Blokken gegenereerd.",
        "Week ingevuld met blokken van 60 minuten.",
        "Bron- en doeldag zijn gelijk; niets overgenomen.",
        "Blokken overgenomen.",
        "Dit blok overlapt met een bestaand blok (08:00-09:30).",
        "Ongeldige starttijd.",
        "Vul een eindtijd in.",
        "Eindtijd moet na de starttijd liggen.",
        "Tijdsblok toegevoegd.",
        "Tijdsblok bijgewerkt.",
        "Tijdsblok verwijderd.",
        "Tijdsblok niet gevonden.",
    ),
    "en": (
        "Unknown action.",
        "Location not found.",
        "Slots generated.",
        "Week filled with 60-minute slots.",
        "Source and target day are the same; nothing copied.",
        "Slots copied.",
        "This slot overlaps with an existing slot (08:00-09:30).",
        "Invalid start time.",
        "Enter an end time.",
        "The end time must be after the start time.",
        "Time slot added.",
        "Time slot updated.",
        "Time slot deleted.",
        "Time slot not found.",
    ),
    "de": (
        "Unbekannte Aktion.",
        "Standort nicht gefunden.",
        "Zeitfenster erzeugt.",
        "Woche mit Zeitfenstern von 60 Minuten gefüllt.",
        "Quell- und Zieltag sind gleich; nichts übernommen.",
        "Zeitfenster übernommen.",
        "Dieses Zeitfenster überschneidet sich mit einem bestehenden Zeitfenster (08:00-09:30).",
        "Ungültige Startzeit.",
        "Gib eine Endzeit ein.",
        "Die Endzeit muss nach der Startzeit liegen.",
        "Zeitfenster hinzugefügt.",
        "Zeitfenster aktualisiert.",
        "Zeitfenster gelöscht.",
        "Zeitfenster nicht gefunden.",
    ),
    "fr": (
        "Action inconnue.",
        "Lieu introuvable.",
        "Créneaux générés.",
        "Semaine remplie avec des créneaux de 60 minutes.",
        "Le jour source et le jour cible sont identiques ; rien n’a été copié.",
        "Créneaux copiés.",
        "Ce créneau chevauche un créneau existant (08:00-09:30).",
        "Heure de début invalide.",
        "Saisissez une heure de fin.",
        "L’heure de fin doit être postérieure à l’heure de début.",
        "Créneau horaire ajouté.",
        "Créneau horaire mis à jour.",
        "Créneau horaire supprimé.",
        "Créneau horaire introuvable.",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenTijdsblokkenTaalTests(FrozenTimeMixin, BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "tijdsblokken"})
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 4
        self.tenant.save()
        rooster = {str(dag): {"open": False, "from": "", "until": ""} for dag in range(1, 8)}
        rooster["1"] = {"open": True, "from": "09:00", "until": "12:00"}
        rooster["7"] = {"open": True, "from": "09:00", "until": "12:00"}
        self.locatie = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Proefwinkel",
            opening_schedule=rooster,
            time_slots_enabled=True,
            slot_capacity_override=2,
        )
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.locatie,
            weekday=1,
            start_time=time(8, 0),
            end_time=time(9, 30),
        )
        for dag in range(1, 7):
            PickupSlot.objects.create(
                tenant=self.tenant,
                location=self.locatie,
                weekday=dag,
                start_time=time(14, 0),
                end_time=time(15, 0),
                capacity_override=1,
            )
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Leegwinkel",
            opening_schedule=rooster,
            time_slots_enabled=True,
        )
        PickupLocation.objects.create(
            tenant=self.tenant, name="Uitwinkel", time_slots_enabled=False
        )
        vandaag = timezone.localdate()
        besteldatum = vandaag  # FrozenTimeMixin: vaste woensdag, nooit zondag
        self.maak_bestelling(
            pickup_location=self.locatie,
            pickup_date=besteldatum,
            pickup_time_start=time(14, 0),
        )

    @staticmethod
    def _toast(html: str) -> str:
        return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)

    def _html(self, taal: str) -> str:
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, self.url), flags=re.S)
        return unescape(self._toast(re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html))))

    def test_tab_per_taal(self) -> None:
        alle_nl = set(TEKSTEN["nl"])
        for taal, teksten in TEKSTEN.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in alle_nl - set(teksten) - GELIJK:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_vandaag_in_bezetting(self) -> None:
        verwacht = {"nl": ">vandaag<", "en": ">today<", "de": ">heute<", "fr": ">aujourd’hui<"}
        for taal, tekst in verwacht.items():
            self.assertIn(tekst, self._html(taal), taal)
        self.assertNotIn(">vandaag<", self._html("en"))

    def test_uit_en_zonder_locaties(self) -> None:
        verwacht = {
            "nl": "Als uit: klant kiest alleen een datum bij afhaal, geen tijd.",
            "en": "If off: the customer only picks a date for collection, no time.",
            "de": "Wenn aus: Kunden wählen bei der Abholung nur ein Datum, keine Uhrzeit.",
            "fr": "Si désactivée : le client choisit uniquement une date pour le retrait",
        }
        hoofdschakelaar = {
            "nl": "Schakel de hoofdtoggle aan om per locatie blokken te configureren.",
            "en": "Turn on the main toggle to configure slots per location.",
            "de": "Schalte den Hauptschalter ein, um Zeitfenster pro Standort zu konfigurieren.",
            "fr": "Activez l’interrupteur principal pour configurer les créneaux par lieu.",
        }
        self.tenant.time_slots_enabled = False
        self.tenant.save()
        for taal in TALEN:
            html = self._html(taal)
            self.assertIn(verwacht[taal], html, taal)
            self.assertIn(hoofdschakelaar[taal], html, taal)
        self.tenant.time_slots_enabled = True
        self.tenant.save()
        Order.objects.filter(tenant=self.tenant).delete()
        PickupLocation.objects.filter(tenant=self.tenant).delete()
        geen = {
            "nl": "Nog geen locaties. Voeg eerst een afhaallocatie toe onder Locaties.",
            "en": "No locations yet. First add a collection point under Locations.",
            "de": "Noch keine Standorte. Füge zuerst unter Standorte einen Abholort hinzu.",
            "fr": "Aucun lieu pour l’instant. Ajoutez d’abord un point de retrait sous Points de vente.",
        }
        for taal in TALEN:
            self.assertIn(geen[taal], self._html(taal), taal)

    def test_waarschuwingen_per_taal(self) -> None:
        from django.utils import translation

        rooster = {
            "1": {"open": True, "from": "09:00", "until": "12:00"},
            "2": {"open": True, "from": "09:00", "until": "12:00"},
        }
        verwacht = {
            "nl": "Open op dinsdag maar nog geen blokken ingesteld.",
            "en": "Open on Tuesday but no slots set up yet.",
            "de": "Am Dienstag geöffnet, aber noch keine Zeitfenster eingerichtet.",
            "fr": "Ouvert le mardi, mais aucun créneau n’est encore défini.",
        }
        for taal, tekst in verwacht.items():
            with translation.override(taal):
                waarschuwingen = config_warnings(self.locatie, rooster, [])
            self.assertIn(tekst, waarschuwingen, taal)

    def test_meldingen_per_taal(self) -> None:
        for i, taal in enumerate(TALEN):
            client = self.client_voor(taal)
            tekst = MELDINGEN[taal]
            start = f"{10 + i}:00"
            eind = f"{10 + i}:30"

            def post(data: dict[str, str], client=client) -> str:  # type: ignore[no-untyped-def]
                antwoord = client.post(self.url, data, follow=True)
                return unescape(self._toast(antwoord.content.decode()))

            loc = str(self.locatie.id)
            self.assertIn(tekst[0], post({"action": "bestaat-niet"}), taal)
            self.assertIn(
                tekst[1], post({"action": "generate_slots", "location_id": "999999"}), taal
            )
            self.assertIn(
                tekst[2],
                post({"action": "generate_slots", "location_id": loc, "block_minutes": "60"}),
                taal,
            )
            self.assertIn(tekst[3], post({"action": "quickstart", "location_id": loc}), taal)
            self.assertIn(
                tekst[4],
                post(
                    {
                        "action": "copy_day",
                        "location_id": loc,
                        "source_weekday": "2",
                        "target_weekday": "2",
                    }
                ),
                taal,
            )
            self.assertIn(
                tekst[5],
                post(
                    {
                        "action": "copy_day",
                        "location_id": loc,
                        "source_weekday": "1",
                        "target_weekday": "7",
                        "overwrite": "1",
                    }
                ),
                taal,
            )
            gegevens = {"action": "create_slot", "location_id": loc, "weekday": "1"}
            self.assertIn(
                tekst[6], post({**gegevens, "start_time": "08:30", "end_time": "09:00"}), taal
            )
            self.assertIn(
                tekst[7], post({**gegevens, "start_time": "xx", "end_time": "09:00"}), taal
            )
            self.assertIn(tekst[8], post({**gegevens, "start_time": "08:30"}), taal)
            self.assertIn(
                tekst[9], post({**gegevens, "start_time": "16:00", "end_time": "15:30"}), taal
            )
            self.assertIn(
                tekst[10],
                post({**gegevens, "weekday": "7", "start_time": start, "end_time": eind}),
                taal,
            )
            blok = PickupSlot.objects.get(
                location=self.locatie, weekday=7, start_time=time(10 + i, 0)
            )
            self.assertIn(
                tekst[11],
                post(
                    {
                        "action": "update_slot",
                        "slot_id": str(blok.id),
                        "weekday": "7",
                        "start_time": start,
                        "end_time": f"{10 + i}:45",
                    }
                ),
                taal,
            )
            self.assertIn(tekst[12], post({"action": "delete_slot", "slot_id": str(blok.id)}), taal)
            self.assertIn(tekst[13], post({"action": "delete_slot", "slot_id": str(blok.id)}), taal)
