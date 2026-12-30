"""Lade: één levering naar een andere dag (PLAN_LEVERING_ANDERE_DAG COMMIT_5).

Basis `_AgendaBase` (klok wo 6 mei 12:00): wekelijks 2x Brood op vrijdag vanaf vr 15 mei,
klaarstaand vr 8 mei.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, override_settings

from accounts.models import CustomerAccount
from announcements.models import Announcement
from core.models import TenantStaff
from core.models.audit_log import ActorType
from recurring_orders.models import SOORT_OVERSLAAN, OrderSchedule, ScheduleRunException
from shop.tests_services_agenda import VR_8, VR_15, VR_22, _AgendaBase
from shop.views.agenda import komend


@override_settings(ROOT_URLCONF="shop.urls")
class _LadeBase(_AgendaBase):
    def _items(self) -> dict[tuple[date, bool], Any]:
        """{(datum, is_orderkaart): KomendItem} voor de klant uit de basis."""
        account = CustomerAccount.objects.get(customer=self.customer, tenant=self.tenant)
        overzicht = self._overzicht(account)
        uit: dict[tuple[date, bool], Any] = {}
        for item in komend(overzicht, account, self.tenant):
            # Een orderkaart in Komend heeft altijd een datum.
            dag: Any = item.rij.datum if item.rij is not None else item.card.effective_date  # type: ignore[union-attr]
            uit[(dag, item.card is not None)] = item
        return uit

    def _overzicht(self, account: CustomerAccount) -> Any:
        from django.utils import timezone

        from orders.services.account_orders_overview import build_for_customer

        return build_for_customer(self.customer, self.tenant, timezone.localdate(), {})

    def _sluiting(self, start: date, eind: date) -> None:
        Announcement.objects.create(
            tenant=self.tenant,
            title="Dicht",
            body="intern briefje",
            start_date=start,
            end_date=eind,
            blocks_orders=True,
            is_active=True,
        )


class LadeAndereDagDataTests(_LadeBase):
    def test_eerste_geplande_levering_mag_alleen_of_voortaan(self) -> None:
        # Staat er nog iets klaar, dan kan verzetten die bestelling meenemen: dan geen voortaan.
        self.assertFalse(self._items()[(VR_15, False)].lade["toon_voortaan"])
        self.klaar.delete()
        lade = self._items()[(VR_15, False)].lade
        self.assertTrue(lade["toon_andere_dag"])
        self.assertFalse(lade["alleen_datum"])
        self.assertTrue(lade["toon_voortaan"])
        self.assertEqual((lade["datum_min"], lade["datum_max"]), ("2026-05-07", "2026-08-04"))
        teksten = lade["datum_teksten"]
        self.assertEqual(teksten["alleen"], "Alleen %(dag)s")
        self.assertEqual(teksten["voortaan"], "Voortaan op %(weekdag)s")
        self.assertEqual(teksten["voortaan_sub"], "Vanaf %(dag)s elke %(weekdag)s")
        self.assertEqual(teksten["melding_alleen"], "Je bestelling van %(oud)s komt nu op %(dag)s.")
        self.assertEqual(
            teksten["melding_samen"], "Je levering van %(oud)s zit nu in je bestelling van %(dag)s."
        )

    def test_latere_levering_en_klaarstaande_alleen_deze_keer(self) -> None:
        items = self._items()
        self.assertFalse(items[(VR_22, False)].lade["toon_voortaan"])
        self.assertTrue(items[(VR_22, False)].lade["toon_andere_dag"])
        klaar = items[(VR_8, True)].lade
        assert klaar is not None
        self.assertTrue(klaar["toon_andere_dag"])
        self.assertFalse(klaar["toon_voortaan"])

    def test_tweewekelijks_en_vaste_weekdagen(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(frequency="biweekly")
        lade = self._items()[(VR_15, False)].lade
        self.assertEqual(
            lade["datum_teksten"]["voortaan_sub"], "Vanaf %(dag)s om de week op %(weekdag)s"
        )
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            frequency="specific_weekdays", weekday_mask=[1, 4]
        )
        eerste = min(d for d, kaart in self._items() if not kaart and d > VR_8)
        self.assertFalse(self._items()[(eerste, False)].lade["toon_voortaan"])

    def test_overgeslagen_heeft_geen_andere_dag(self) -> None:
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=VR_22,
            soort=SOORT_OVERSLAAN,
            regels=[],
            created_by_actor=ActorType.CUSTOMER,
        )
        self.assertFalse(self._items()[(VR_22, False)].lade["toon_andere_dag"])

    def test_dichte_dag_opent_op_de_datumkeuze(self) -> None:
        self._sluiting(VR_22, VR_22)
        lade = self._items()[(VR_22, False)].lade
        self.assertTrue(lade["alleen_datum"])
        self.assertFalse(lade["toon_voortaan"])
        self.assertNotIn("intern briefje", json.dumps(lade))

    def test_dichte_dag_in_de_pauze_en_vervallen_bestelling_geen_lade(self) -> None:
        self._sluiting(VR_22, VR_22)
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(paused_until=VR_22)
        self.assertIsNone(self._items()[(VR_22, False)].lade)
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(paused_until=None)
        vervallen = self._klaarstaand(VR_22)
        vervallen.status = "cancelled"
        vervallen.save(update_fields=["status"])
        self.assertIsNone(self._items()[(VR_22, False)].lade)


class LadeAndereDagRenderTests(_LadeBase):
    """De pagina in vier talen: knop, datumveld, de samenvoegvraag (COMMIT_8) en de dichte rij."""

    VERWACHT = {
        "nl": (
            "Andere dag",
            "Nieuwe dag",
            "Alleen deze keer of voortaan?",
            "Samenvoegen",
            "Toch apart",
        ),
        "en": (
            "Other day",
            "New day",
            "Just this once or from now on?",
            "Combine",
            "Keep separate",
        ),
        "de": (
            "Anderer Tag",
            "Neuer Tag",
            "Nur dieses Mal oder ab jetzt immer?",
            "Zusammenlegen",
            "Doch getrennt",
        ),
        "fr": (
            "Autre jour",
            "Nouveau jour",
            "Seulement cette fois ou désormais ?",
            "Regrouper",
            "Garder séparée",
        ),
    }

    def setUp(self) -> None:
        super().setUp()
        klant = User.objects.create_user(username="lade-dag", password="pw")
        TenantStaff.objects.filter(user=klant).delete()
        CustomerAccount.objects.filter(customer=self.customer, tenant=self.tenant).update(
            user=klant, allows_on_account=True, is_active=True
        )
        self.browser = Client()
        self.browser.login(username="lade-dag", password="pw")
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])

    def test_lade_en_dichte_rij_in_vier_talen(self) -> None:
        self._sluiting(VR_22, VR_22)
        for taal, verwacht in self.VERWACHT.items():
            with self.subTest(taal=taal):
                # Een ingelogde klant volgt zijn eigen taalvoorkeur, niet de cookie.
                self.customer.language_preference = taal
                self.customer.save(update_fields=["language_preference"])
                html = self.browser.get("/account/bestellingen/").content.decode()
                html = " ".join(html.split())
                for stuk in verwacht:
                    self.assertIn(stuk, html)
                self.assertIn('id="lade-nieuwe-dag"', html)
                self.assertIn('for="lade-nieuwe-dag"', html)
                lade_id = f"lade-{self.schedule.pk}-2026-05-22"
                self.assertIn(f"$dispatch('lade-open', '{lade_id}')", html)
                self.assertNotIn("intern briefje", html)
