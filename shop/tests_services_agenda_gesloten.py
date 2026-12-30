"""Gesloten dagen in de agenda (PLAN_LEVERING_ANDERE_DAG COMMIT_1).

Basis `_AgendaBase` (klok wo 6 mei 12:00): wekelijks 2x Brood vanaf vr 15 mei, klaarstaand vr 8 mei.
Een ritmedag die op een blokkerende sluiting valt is geen gewone levering: de eerste wordt één rij
"gesloten" met de einddatum van de sluiting, de volgende in dezelfde sluiting vallen weg.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from django.db import connection
from django.template.loader import render_to_string
from django.test.utils import CaptureQueriesContext
from django.utils import translation

from announcements.models import Announcement
from core.models import Tenant
from orders.models import PickupLocation
from shop.services.agenda import komende_leveringen
from shop.tests_services_agenda import VR_8, VR_15, VR_22, _AgendaBase
from shop.views.agenda import KomendItem

VR_5_JUN = date(2026, 6, 5)
ZA_30_MEI = date(2026, 5, 30)


class _GeslotenBase(_AgendaBase):
    def _sluiting(
        self,
        start: date,
        eind: date,
        *,
        tenant: Tenant | None = None,
        locaties: Sequence[PickupLocation] = (),
        **extra: bool,
    ) -> Announcement:
        velden = {"blocks_orders": True, "is_active": True}
        velden.update(extra)
        sluiting = Announcement.objects.create(
            tenant=tenant or self.tenant,
            title="Dicht",
            body="intern briefje",
            start_date=start,
            end_date=eind,
            **velden,
        )
        if locaties:
            sluiting.pickup_locations.set(locaties)
        return sluiting


class AgendaGeslotenTests(_GeslotenBase):
    def test_sluiting_over_twee_ritmedagen_is_een_rij(self) -> None:
        self._sluiting(date(2026, 5, 20), ZA_30_MEI)
        rijen = komende_leveringen(self.customer, self.tenant)
        self.assertEqual(
            [(r.datum, r.soort) for r in rijen],
            [(VR_8, "klaarstaand"), (VR_15, "gepland"), (VR_22, "gesloten"), (VR_5_JUN, "gepland")],
        )
        dicht = rijen[2]
        self.assertEqual(dicht.dicht_tot, ZA_30_MEI)
        self.assertEqual(dicht.status_label, "Bakkerij dicht")
        self.assertEqual(dicht.regels, [])
        # Te verzetten naar een andere dag (COMMIT_5); de lade biedt alleen de datumkeuze.
        self.assertTrue(dicht.te_wijzigen)

    def test_sluiting_op_het_eigen_afhaalpunt_telt(self) -> None:
        self._sluiting(VR_22, VR_22, locaties=[self.location])
        self.assertIn((VR_22, "gesloten"), self._agenda())

    def test_sluiting_op_een_ander_afhaalpunt_telt_niet(self) -> None:
        ander = PickupLocation.objects.create(tenant=self.tenant, name="Markt", address="Plein 1")
        self._sluiting(VR_22, VR_22, locaties=[ander])
        self.assertIn((VR_22, "gepland"), self._agenda())

    def test_inactief_of_niet_blokkerend_telt_niet(self) -> None:
        self._sluiting(VR_22, VR_22, is_active=False)
        self._sluiting(VR_22, VR_22, blocks_orders=False)
        self.assertIn((VR_22, "gepland"), self._agenda())

    def test_sluiting_van_een_andere_tenant_telt_niet(self) -> None:
        self._sluiting(VR_22, VR_22, tenant=self.other_tenant)
        self.assertIn((VR_22, "gepland"), self._agenda())

    def test_gesloten_gaat_voor_pauze(self) -> None:
        from recurring_orders.models import OrderSchedule

        OrderSchedule.objects.filter(pk=self.schedule.pk).update(paused_until=VR_22)
        self._sluiting(VR_22, VR_22)
        self.assertIn((VR_22, "gesloten"), self._agenda())

    def test_querytelling_hangt_niet_af_van_het_aantal_sluitingen(self) -> None:
        self._sluiting(date(2026, 5, 20), ZA_30_MEI)
        with CaptureQueriesContext(connection) as een:
            komende_leveringen(self.customer, self.tenant)
        self._sluiting(date(2026, 6, 10), date(2026, 6, 20), locaties=[self.location])
        self._sluiting(date(2026, 7, 1), date(2026, 7, 5))
        with CaptureQueriesContext(connection) as drie:
            komende_leveringen(self.customer, self.tenant, per_afspraak=8)
        self.assertEqual(len(drie), len(een), [q["sql"][:80] for q in drie.captured_queries])


class AgendaGeslotenNaDoorschuivenTests(_GeslotenBase):
    """Koude blik COMMIT_1: de cron schuift `next_run_date` vóór de sluiting al voorbij."""

    def test_sluiting_blijft_zichtbaar_als_de_cron_al_doorschoof(self) -> None:
        from recurring_orders.models import OrderSchedule

        self._klaarstaand(VR_15)
        self._sluiting(date(2026, 5, 20), ZA_30_MEI)
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(next_run_date=VR_5_JUN)
        self.assertEqual(
            self._agenda(),
            [
                (VR_8, "klaarstaand"),
                (VR_15, "klaarstaand"),
                (VR_22, "gesloten"),
                (VR_5_JUN, "gepland"),
            ],
        )

    def test_door_sluiting_geannuleerde_bestelling_is_gesloten_niet_overgeslagen(self) -> None:
        from recurring_orders.models import OrderSchedule

        self._klaarstaand(VR_15)
        dicht = self._klaarstaand(VR_22)
        dicht.status = "cancelled"
        dicht.save(update_fields=["status"])
        self._sluiting(VR_22, VR_22)
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(next_run_date=date(2026, 5, 29))
        rijen = self._agenda()
        self.assertIn((VR_22, "gesloten"), rijen)
        self.assertNotIn((VR_22, "overgeslagen"), rijen)

    def test_lange_sluiting_bij_dagelijks_ritme_laat_leveringen_erna_zien(self) -> None:
        from recurring_orders.models import FREQUENCY_CUSTOM_INTERVAL, OrderSchedule

        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            frequency=FREQUENCY_CUSTOM_INTERVAL, interval_days=1, next_run_date=date(2026, 5, 9)
        )
        self._sluiting(date(2026, 5, 10), date(2026, 7, 31))
        rijen = self._agenda()
        self.assertIn((date(2026, 5, 10), "gesloten"), rijen)
        self.assertIn((date(2026, 8, 1), "gepland"), rijen)


class AgendaGeslotenRonde2Tests(_GeslotenBase):
    """Koude blik ronde 2: verzette eerste dichte dag en een latere start."""

    def test_verzette_eerste_dichte_dag_laat_de_volgende_dichte_dag_zien(self) -> None:
        from recurring_orders.models import OrderSchedule

        verzet = self._klaarstaand(VR_15)
        verzet.pickup_date = date(2026, 5, 14)
        verzet.save(update_fields=["pickup_date"])
        self._sluiting(VR_15, ZA_30_MEI)
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(next_run_date=VR_5_JUN)
        rijen = self._agenda()
        self.assertIn((VR_22, "gesloten"), rijen)
        self.assertIn((VR_5_JUN, "gepland"), rijen)

    def test_geen_dichte_dag_voor_de_start_van_de_vaste_bestelling(self) -> None:
        from recurring_orders.models import OrderSchedule

        vr_29 = date(2026, 5, 29)
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            start_date=vr_29, next_run_date=vr_29
        )
        self._sluiting(VR_22, VR_22)
        self.assertNotIn((VR_22, "gesloten"), self._agenda())


class AgendaVerVooruitTests(_GeslotenBase):
    """Koude blik ronde 3: een reeks die ver vooruit begint houdt zijn rijen."""

    def test_dagelijks_ritme_ver_vooruit_houdt_zijn_rijen(self) -> None:
        from recurring_orders.models import FREQUENCY_CUSTOM_INTERVAL, OrderSchedule

        zo_20_jun = date(2026, 6, 20)
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            frequency=FREQUENCY_CUSTOM_INTERVAL,
            interval_days=1,
            start_date=zo_20_jun,
            next_run_date=zo_20_jun,
        )
        self._sluiting(date(2026, 5, 20), ZA_30_MEI)
        rijen = self._agenda()
        # Klaarstaand 8 mei telt mee voor de vier; de sluiting ligt vóór de start.
        self.assertEqual(
            rijen,
            [
                (VR_8, "klaarstaand"),
                (zo_20_jun, "gepland"),
                (date(2026, 6, 21), "gepland"),
                (date(2026, 6, 22), "gepland"),
            ],
        )


class AgendaSluitingOverBeginTests(_GeslotenBase):
    """Koude blik ronde 4: een sluiting over de dag vóór én op next_run_date is één rij."""

    def test_sluiting_over_begin_geeft_een_rij(self) -> None:
        from recurring_orders.models import SOORT_OVERSLAAN, OrderSchedule

        self._uitzondering(VR_15, SOORT_OVERSLAAN)
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(next_run_date=VR_22)
        self._sluiting(date(2026, 5, 14), date(2026, 5, 23))
        self.assertEqual(
            self._agenda(),
            [
                (VR_8, "klaarstaand"),
                (VR_15, "gesloten"),
                (date(2026, 5, 29), "gepland"),
                (VR_5_JUN, "gepland"),
            ],
        )


class AgendaVerzetEnDichtTests(_GeslotenBase):
    """Koude blik ronde 5: verzette bestelling vervalt doordat haar afhaaldag dicht gaat."""

    def test_verzette_bestelling_op_dichte_dag_is_gesloten_niet_overgeslagen(self) -> None:
        verzet = self._klaarstaand(VR_15)
        verzet.pickup_date = date(2026, 5, 14)
        verzet.status = "cancelled"
        verzet.save(update_fields=["pickup_date", "status"])
        self._sluiting(date(2026, 5, 14), date(2026, 5, 14))
        rijen = self._agenda()
        self.assertIn((date(2026, 5, 14), "gesloten"), rijen)
        self.assertNotIn((VR_15, "overgeslagen"), rijen)
        self.assertNotIn((VR_15, "gepland"), rijen)


class AgendaRijGeslotenRenderTests(_GeslotenBase):
    VERWACHT = {
        "nl": ("Bakkerij dicht t/m zaterdag 30 mei", "Bakkerij dicht</span>"),
        "en": ("Bakery closed until Saturday 30 May", "Bakery closed</span>"),
        "de": ("Bäckerei geschlossen bis Samstag, 30. Mai", "Bäckerei geschlossen</span>"),
        "fr": ("Boulangerie fermée jusqu’au samedi 30 mai", "Boulangerie fermée</span>"),
    }

    def test_rij_toont_dicht_tot_en_geen_lade_en_geen_interne_tekst(self) -> None:
        self._sluiting(date(2026, 5, 20), ZA_30_MEI)
        rij = next(
            r for r in komende_leveringen(self.customer, self.tenant) if r.soort == "gesloten"
        )
        for taal, verwacht in self.VERWACHT.items():
            with self.subTest(taal=taal), translation.override(taal):
                html = " ".join(
                    render_to_string(
                        "shop/account/_agenda_rij.html", {"item": KomendItem(rij=rij)}
                    ).split()
                )
                for stuk in verwacht:
                    self.assertIn(stuk, html)
                self.assertIn("account-order-card--gedempt", html)
                self.assertNotIn("lade-open", html)
                self.assertNotIn("intern briefje", html)
