"""Kaart van de vaste bestelling in Mijn bestellingen in de taal van de klant (tekstbatch 61T006).

Basis `_AgendaBase` (klok wo 6 mei 12:00): wekelijks 2x Brood, klaarstaand vr 8 mei (BLU-2026-0002).
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import translation

from accounts.models import CustomerAccount
from core.models import TenantStaff
from recurring_orders.models import OrderSchedule
from shop.tests_services_agenda import _AgendaBase
from shop.views.recurring import _dag_sets, _regel_extra

VERWACHT = {
    "nl": (
        "Volgende: <strong>vrijdag 08 mei 2026</strong>",
        "Je bestelling van vrijdag 08 mei staat klaar (BLU-2026-0002).",
        "Iets erbij of eraf kan tot woensdag 06 mei, 18:00.",
        "Locatie: Winkel Centrum",
        "€ 10,90",
    ),
    "en": (
        "Next: <strong>Friday 8 May 2026</strong>",
        "Your order for Friday 8 May has been created (BLU-2026-0002).",
        "You can add or remove items until Wednesday 6 May, 18:00.",
        "Location: Winkel Centrum",
        "€10.90",
    ),
    "de": (
        "Nächste: <strong>Freitag, 8. Mai 2026</strong>",
        "Deine Bestellung für Freitag, 8. Mai ist angelegt (BLU-2026-0002).",
        "Standort: Winkel Centrum",
        "10,90 €",
    ),
    "fr": (
        "Prochaine : <strong>vendredi 8 mai 2026</strong>",
        "Votre commande du vendredi 8 mai est créée (BLU-2026-0002).",
        "Lieu : Winkel Centrum",
        "10,90 €",
    ),
}


class _KaartBase(_AgendaBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        klant = User.objects.create_user(username="kaart-taal", password="pw")
        TenantStaff.objects.filter(user=klant).delete()
        CustomerAccount.objects.filter(customer=self.customer, tenant=self.tenant).update(
            user=klant, allows_on_account=True, is_active=True
        )
        self.browser = Client()
        self.browser.force_login(klant)

    def _html(self, taal: str) -> str:
        self.customer.language_preference = taal
        self.customer.save(update_fields=["language_preference"])
        response = self.browser.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())


@override_settings(ROOT_URLCONF="shop.urls")
class VasteBestellingKaartTaalTests(_KaartBase):
    def test_kaart_in_vier_talen(self) -> None:
        self.location.name = "Winkel Centrum"
        self.location.save(update_fields=["name"])
        for taal, teksten in VERWACHT.items():
            with self.subTest(taal=taal):
                html = self._html(taal)
                for tekst in teksten:
                    self.assertIn(tekst, html)

    def test_eigen_interval_meervoud_en_locatienaam_ge_escaped(self) -> None:
        self.location.name = "<b>Kraam</b>"
        self.location.save(update_fields=["name"])
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            frequency="custom_interval", interval_days=3
        )
        html = self._html("de")
        self.assertIn("Alle 3 Tage", html)
        self.assertIn("Standort: &lt;b&gt;Kraam&lt;/b&gt;", html)
        self.assertNotIn("<b>Kraam</b>", html)
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(interval_days=1)
        self.assertIn("Elke dag", self._html("nl"))
        self.assertIn("Every day", self._html("en"))


KNOPPEN = {
    "nl": (
        "Sla over",
        "Pauzeer",
        "Eenmalig toevoegen",
        "Stoppen",
        "Eenmalig erbij voor vrijdag 08 mei",
    ),
    "en": ("Skip", "Pause", "Add one-off", "Stop", "One-off extra for Friday 8 May"),
    "de": (
        "Auslassen",
        "Pausieren",
        "Einmalig hinzufügen",
        "Beenden",
        "Einmalig dazu für Freitag, 8. Mai",
    ),
    "fr": ("Sauter", "Mettre en pause", "Ajouter une fois", "Arrêter", "pour le vendredi 8 mai"),
}


@override_settings(ROOT_URLCONF="shop.urls")
class VasteBestellingKnoppenTaalTests(_KaartBase):
    """Knoppen, statuschip, wachtzin en extra-venster (tekstbatch 61T007)."""

    def test_knoppen_en_extra_venster_in_vier_talen(self) -> None:
        for taal, teksten in KNOPPEN.items():
            with self.subTest(taal=taal):
                html = self._html(taal)
                for tekst in teksten:
                    self.assertIn(f"{tekst}", html)

    def test_pauze_en_wacht_statuschip_en_wachtzin(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(paused_until=date(2026, 6, 12))
        self.assertIn('badge">Gepauzeerd tot 12 jun<', self._html("nl"))
        self.assertIn('badge">Pausiert bis 12. Juni<', self._html("de"))
        self.assertIn("Hervat", self._html("nl"))
        self.assertIn("Reprendre", self._html("fr"))
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            paused_until=None, is_active=False, awaiting_confirmation=True
        )
        html = self._html("en")
        self.assertIn('badge">Waiting for you<', html)
        self.assertIn("Your recurring order is still waiting for your confirmation.", html)
        self.assertIn("Withdraw request", html)
        self.assertIn('badge">Wacht op jou<', self._html("nl"))


@override_settings(ROOT_URLCONF="shop.urls")
class BewerkpaneelTaalTests(_KaartBase):
    """Velden en meldingen van het bewerkpaneel (tekstbatch 61T008)."""

    def test_velden_weekdagknoppen_en_interval_in_duits(self) -> None:
        html = self._html("de")
        self.assertIn('rec-edit-header-label">Bearbeiten<', html)
        self.assertIn("in ['mo','di','mi','do','fr','sa','so']\"", html)
        self.assertIn("'Standort an diesem Tag geschlossen'", html)
        self.assertIn('rec-interval-wrap"> Alle <input', html)
        self.assertIn('max="365"> Tage </span>', html)
        self.assertIn('aria-label="Zeile entfernen"', html)
        self.assertIn('x-text="euro(parseFloat(line.unit_price_eur) * line.quantity)"', html)
        self.assertIn(
            "Das gilt auch für deine Bestellung für <strong>Freitag, 8. Mai</strong> (BLU-2026-0002)",
            html,
        )

    def test_nl_blijft_woordelijk_en_frans_in_kies_een_dag(self) -> None:
        html = self._html("nl")
        self.assertIn("in ['ma','di','wo','do','vr','za','zo']\"", html)
        self.assertIn('rec-interval-wrap"> Elke <input', html)
        self.assertIn("Aanpassen kan nog tot woensdag 06 mei, 18:00.", html)
        self.assertIn("'Choisissez un jour'", self._html("fr"))

    def test_bezorgadres_onbekend_in_taal(self) -> None:
        assert self.schedule.template is not None
        self.schedule.template.fulfilment_type = "delivery"
        self.schedule.template.pickup_location = None
        self.schedule.template.save(update_fields=["fulfilment_type", "pickup_location"])
        self.assertIn("Lieferadresse: noch nicht bekannt", self._html("de"))
        self.assertIn("Bezorgadres: nog niet bekend", self._html("nl"))


def _regel(weekday: int | None, aantal: int, naam: str) -> Any:
    return SimpleNamespace(weekday=weekday, quantity=aantal, product=SimpleNamespace(name=naam))


class DagSetsEnRegelExtraTaalTests(_AgendaBase):
    def test_dagsets_zin_in_taal_productnaam_letterlijk(self) -> None:
        regels = [_regel(1, 2, "Croissant"), _regel(1, 1, "Pain d'épi"), _regel(4, 3, "Desem")]
        schedule = SimpleNamespace(
            template=SimpleNamespace(lines=SimpleNamespace(all=lambda: regels))
        )
        verwacht = {
            "nl": ["Op dinsdag: 2x Croissant, 1x Pain d'épi.", "Op vrijdag: 3x Desem."],
            "en": ["On Tuesday: 2x Croissant, 1x Pain d'épi.", "On Friday: 3x Desem."],
            "de": ["Am Dienstag: 2x Croissant, 1x Pain d'épi.", "Am Freitag: 3x Desem."],
            "fr": ["Le mardi : 2x Croissant, 1x Pain d'épi.", "Le vendredi : 3x Desem."],
        }
        for taal, zinnen in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(_dag_sets(schedule), zinnen)

    def test_regel_extra_alleen_het_woord_tekst_vertaald(self) -> None:
        line = SimpleNamespace(selected_options=[{"name": "Gesneden"}], custom_text="Voor Els")
        with translation.override("nl"):
            self.assertEqual(_regel_extra(line), "Gesneden, tekst: Voor Els")
        with translation.override("fr"):
            self.assertEqual(_regel_extra(line), "Gesneden, texte : Voor Els")
