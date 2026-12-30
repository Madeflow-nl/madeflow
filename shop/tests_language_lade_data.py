"""Zinnen uit `lade_data` in de taal van de klant (tekstbatch 61T018).

Basis `_AgendaBase` (klok wo 6 mei 12:00): wekelijks 2x Brood op vrijdag vanaf 15 mei,
klaarstaand vr 8 mei. NL staat woordelijk in `shop.tests_levering_lade`.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.test import override_settings
from django.utils import translation

from core.models.audit_log import ActorType
from recurring_orders.models import SOORT_OVERSLAAN, ScheduleRunException
from shop.services.agenda import komende_leveringen
from shop.tests_services_agenda import VR_15, VR_22, _AgendaBase
from shop.views.agenda import _vol_tekst, lade_data


@override_settings(ROOT_URLCONF="shop.urls")
class LadeDataTaalTests(_AgendaBase):
    def _lade(self, dag: date, taal: str) -> dict[str, Any]:
        rij = next(r for r in komende_leveringen(self.customer, self.tenant) if r.datum == dag)
        with translation.override(taal):
            return lade_data(rij)

    def test_geplande_levering_in_het_duits(self) -> None:
        lade = self._lade(VR_15, "de")
        self.assertEqual(lade["titel"], "Deine Bestellung für Freitag, 15. Mai")
        self.assertEqual(lade["alleen_titel"], "Nur Fr 15. Mai")
        self.assertEqual(lade["volgende_sub"], "Deine wiederkehrende Bestellung ändert sich mit")
        self.assertEqual(
            lade["melding_alleen"],
            "Nur Fr 15. Mai wurde geändert. Deine wiederkehrende Bestellung bleibt, wie sie ist.",
        )
        self.assertTrue(lade["tot"].startswith("Ändern geht bis Mi 13. Mai"), lade["tot"])

    def test_geplande_levering_in_het_engels_en_frans(self) -> None:
        en = self._lade(VR_15, "en")
        self.assertEqual(en["titel"], "Your order for Friday 15 May")
        self.assertEqual(
            en["melding_overslaan"],
            "You’re skipping Fri 15 May. Your recurring order stays as it is.",
        )
        fr = self._lade(VR_15, "fr")
        self.assertEqual(fr["titel"], "Votre commande du vendredi 15 mai")
        self.assertTrue(fr["alleen_titel"].startswith("Seulement le "), fr["alleen_titel"])

    def test_overgeslagen_in_het_engels(self) -> None:
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=VR_22,
            soort=SOORT_OVERSLAAN,
            regels=[],
            created_by_actor=ActorType.CUSTOMER,
        )
        lade = self._lade(VR_22, "en")
        self.assertEqual(lade["melding_gewoon"], "On Fri 22 May you’ll get your usual order again.")

    def test_vol_tekst_met_meervoud_en_voegwoord(self) -> None:
        dag = date(2026, 5, 8)
        with translation.override("en"):
            self.assertEqual(
                _vol_tekst(["Brood", "Croissant"], dag),
                "Brood and Croissant are full on Fri 8 May. You can still choose from the rest.",
            )
        with translation.override("de"):
            self.assertEqual(
                _vol_tekst(["Brood"], dag),
                "Brood ist am Fr 8. Mai ausgebucht. Aus dem Rest kannst du noch etwas wählen.",
            )
        with translation.override("nl"):
            self.assertEqual(
                _vol_tekst(["Brood", "Croissant"], dag),
                "Brood en Croissant zijn vol op vr 8 mei. Van de rest kun je nog iets kiezen.",
            )

    def test_eenmalig_erbij_in_het_frans(self) -> None:
        from recurring_orders.services.extra_lines import add_extra_line

        add_extra_line(self.schedule, self.brood, 1, actor_user=self.user)
        rij = next(
            r for r in komende_leveringen(self.customer, self.tenant) if r.order == self.klaar
        )
        with translation.override("fr"):
            self.assertEqual(lade_data(rij)["extra_tekst"], "En plus, une seule fois : 1x Brood.")
