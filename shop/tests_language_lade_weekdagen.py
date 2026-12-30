"""Lade-zinnen met een weekdag-meervoud (61T019) en zonder weekdag (61T020) per taal.

Basis `_AgendaBase` (klok wo 6 mei 12:00): wekelijks 2x Brood op vrijdag vanaf 15 mei.
NL staat woordelijk in `shop.tests_levering_lade`.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.test import override_settings
from django.utils import translation

from recurring_orders.models import OrderSchedule
from shop.services.agenda import komende_leveringen
from shop.tests_services_agenda import VR_15, _AgendaBase
from shop.views.agenda import _meervoud_taal, lade_data


@override_settings(ROOT_URLCONF="shop.urls")
class LadeWeekdagMeervoudTests(_AgendaBase):
    def _lade(self, taal: str, dag: date | None = None, weekdag: int | None = None) -> Any:
        rijen = komende_leveringen(self.customer, self.tenant)
        if dag is not None:
            rij = next(r for r in rijen if r.datum == dag)
        else:
            rij = next(r for r in rijen if r.datum.weekday() == weekdag and r.order is None)
        with translation.override(taal):
            return lade_data(rij)

    def test_wekelijks_in_het_duits(self) -> None:
        lade = self._lade("de", dag=VR_15)
        self.assertEqual(lade["vraag"], "Für welche Freitage?")
        self.assertEqual(lade["volgende_titel"], "Fr 15. Mai und alle folgenden Freitage")
        self.assertEqual(
            lade["melding_volgende"], "Ab Fr 15. Mai gilt das für alle folgenden Freitage."
        )

    def test_wekelijks_in_het_engels_en_frans(self) -> None:
        en = self._lade("en", dag=VR_15)
        self.assertEqual(en["vraag"], "Which Fridays?")
        self.assertEqual(en["volgende_titel"], "Fri 15 May and all following Fridays")
        fr = self._lade("fr", dag=VR_15)
        self.assertEqual(fr["vraag"], "Pour quels vendredis ?")
        self.assertTrue(fr["volgende_titel"].startswith("V"), fr["volgende_titel"])
        self.assertTrue(
            fr["volgende_titel"].endswith(" et tous les vendredis suivants"), fr["volgende_titel"]
        )

    def test_meerdere_weekdagen_noemt_de_andere_dagen_in_de_taal(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            frequency="specific_weekdays", weekday_mask=[0, 1, 4]
        )
        en = self._lade("en", weekdag=1)
        self.assertEqual(en["vraag"], "Which Tuesdays?")
        self.assertEqual(en["volgende_sub"], "Your Mondays and Fridays stay as they are")
        de = self._lade("de", weekdag=1)
        self.assertEqual(de["volgende_sub"], "Deine Montage und Freitage bleiben, wie sie sind")
        fr = self._lade("fr", weekdag=1)
        self.assertEqual(fr["volgende_sub"], "Vos lundis et vendredis restent inchangés")
        nl = self._lade("nl", weekdag=1)
        self.assertEqual(nl["volgende_sub"], "Je maandagen en vrijdagen blijven zoals ze zijn")

    def test_alle_zeven_meervouden_per_taal(self) -> None:
        verwacht = {
            "nl": "zondagen",
            "en": "Sundays",
            "de": "Sonntage",
            "fr": "dimanches",
        }
        for taal, zondag in verwacht.items():
            with translation.override(taal):
                namen = [_meervoud_taal(d) for d in range(7)]
            self.assertEqual(len(set(namen)), 7, taal)
            self.assertEqual(namen[6], zondag)


@override_settings(ROOT_URLCONF="shop.urls")
class LadeLeveringenTests(_AgendaBase):
    """Zonder weekdag-ritme: "leveringen" als eigen zinnen (tekstbatch 61T020)."""

    def _lade(self, taal: str) -> Any:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(frequency="monthly")
        rij = next(r for r in komende_leveringen(self.customer, self.tenant) if r.datum == VR_15)
        with translation.override(taal):
            return lade_data(rij)

    def test_maandelijks_in_drie_talen(self) -> None:
        en = self._lade("en")
        self.assertEqual(en["vraag"], "Which deliveries?")
        self.assertEqual(en["volgende_titel"], "Fri 15 May and all following deliveries")
        de = self._lade("de")
        self.assertEqual(
            de["melding_volgende"], "Ab Fr 15. Mai gilt das für alle folgenden Lieferungen."
        )
        fr = self._lade("fr")
        self.assertEqual(fr["vraag"], "Pour quelles livraisons ?")
        self.assertTrue(
            fr["volgende_titel"].endswith(" et toutes les livraisons suivantes"),
            fr["volgende_titel"],
        )

    def test_maandelijks_nl_woordelijk(self) -> None:
        nl = self._lade("nl")
        self.assertEqual(nl["vraag"], "Voor welke leveringen?")
        self.assertEqual(nl["volgende_titel"], "Vr 15 mei en alle volgende leveringen")
        self.assertEqual(
            nl["melding_volgende"], "Vanaf vr 15 mei geldt dit voor alle volgende leveringen."
        )
