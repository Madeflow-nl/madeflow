"""Agenda na samenvoegen met een losse bestelling (PLAN_LEVERING_ANDERE_DAG COMMIT_8).

Basis `_GeslotenBase` (klok wo 6 mei 12:00): wekelijks 2x Brood vanaf vr 15 mei, klaarstaand
vr 8 mei. De levering van vr 22 mei gaat bij een losse bestelling op do 21 mei.
"""

from __future__ import annotations

from datetime import date

from django.template.loader import render_to_string
from django.utils import translation

from orders.models import Order
from recurring_orders.services.levering_samenvoegen import (
    voeg_geplande_samen,
    voeg_klaarstaande_samen,
)
from shop.services.agenda import AgendaRij, komende_leveringen
from shop.tests_services_agenda import VR_8, VR_22
from shop.tests_services_agenda_gesloten import _GeslotenBase
from shop.views.agenda import KomendItem

DO_21 = date(2026, 5, 21)
DI_12 = date(2026, 5, 12)


class _SamenBase(_GeslotenBase):
    def _samen(self, run_date: date = VR_22, dag: date = DO_21) -> Order:
        losse = self._los(dag)
        return voeg_geplande_samen(self.schedule, run_date, losse, self.user, "customer")

    def _rij(self, dag: date) -> AgendaRij:
        rijen = komende_leveringen(self.customer, self.tenant)
        return next(r for r in rijen if r.datum == dag and r.schedule is not None)


class AgendaSamengevoegdTests(_SamenBase):
    def test_ritmedag_is_een_rij_bij_de_losse_bestelling(self) -> None:
        self._samen()
        agenda = self._agenda()
        self.assertIn((DO_21, "los"), agenda)
        self.assertIn((VR_22, "overgeslagen"), agenda)
        self.assertNotIn((VR_22, "gepland"), agenda)
        rij = self._rij(VR_22)
        self.assertEqual((rij.samengevoegd_op, rij.te_wijzigen), (DO_21, False))
        self.assertEqual(rij.status_label, "Samengevoegd")

    def test_dichte_ritmedag_toont_de_losse_bestelling_niet_dicht(self) -> None:
        self._sluiting(VR_22, VR_22)
        self._samen()
        self.assertNotIn((VR_22, "gesloten"), self._agenda())
        self.assertEqual(self._rij(VR_22).samengevoegd_op, DO_21)

    def test_klaarstaande_die_erbij_ging_is_niet_overgeslagen(self) -> None:
        losse = self._los(DI_12)
        voeg_klaarstaande_samen(self.schedule, self.klaar, VR_8, losse, self.user, "customer")
        rij = self._rij(VR_8)
        self.assertEqual((rij.soort, rij.samengevoegd_op), ("overgeslagen", DI_12))
        self.assertEqual(
            [r.datum for r in komende_leveringen(self.customer, self.tenant)].count(VR_8), 1
        )

    def test_vervalt_de_losse_dan_gewoon_overgeslagen(self) -> None:
        losse = self._samen()
        Order.objects.filter(pk=losse.pk).update(status="cancelled")
        rij = self._rij(VR_22)
        self.assertEqual((rij.soort, rij.samengevoegd_op), ("overgeslagen", None))


class AgendaSamengevoegdRenderTests(_SamenBase):
    VERWACHT = {
        "nl": ("Bij je bestelling van donderdag 21 mei", "Samengevoegd</span>"),
        "en": ("With your order of Thursday 21 May", "Combined</span>"),
        "de": ("Bei deiner Bestellung vom Donnerstag, 21. Mai", "Zusammengelegt</span>"),
        "fr": ("Avec votre commande du jeudi 21 mai", "Regroupée</span>"),
    }

    def test_rij_noemt_de_dag_van_de_losse_bestelling_zonder_knop(self) -> None:
        self._samen()
        rij = self._rij(VR_22)
        for taal, verwacht in self.VERWACHT.items():
            with self.subTest(taal=taal), translation.override(taal):
                html = " ".join(
                    render_to_string(
                        "shop/account/_agenda_rij.html", {"item": KomendItem(rij=rij)}
                    ).split()
                )
                for stuk in verwacht:
                    self.assertIn(stuk, html)
                self.assertNotIn("lade-open", html)


class AgendaVerzetteKlaarstaandeTests(_SamenBase):
    """Koude blik COMMIT_8: eerder verzet (ritmedag vr 8, leverdag za 9) en dan samengevoegd."""

    def test_een_rij_op_de_ritmedag_geen_overgeslagen_dagen(self) -> None:
        from recurring_orders.services.levering_scope import wijzig_alleen_deze

        za_9 = date(2026, 5, 9)
        Order.objects.filter(pk=self.klaar.pk).update(pickup_date=za_9)
        self._los(DI_12)
        wijzig_alleen_deze(
            self.schedule,
            za_9,
            actie="datum",
            nieuwe_datum=DI_12,
            samenvoegen=True,
            actor_user=self.user,
        )
        agenda = self._agenda()
        self.assertIn((VR_8, "overgeslagen"), agenda)
        self.assertNotIn((za_9, "overgeslagen"), agenda)
        self.assertEqual([d for d, _ in agenda].count(VR_8), 1)
        self.assertEqual(self._rij(VR_8).samengevoegd_op, DI_12)
