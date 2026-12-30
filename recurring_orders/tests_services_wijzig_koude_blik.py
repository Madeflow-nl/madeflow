"""Bevindingen 1 t/m 5 van de koude blik op wijzigen (3 okt 2026), elk met een test.

Fixtures uit `tests_services_extra_in_order`: FIXED_NOW woensdag 6 mei 2026 12:00,
cutoff 18:00 + 2 dagen, vaste bestelling 2x Brood wekelijks (volgende keer vrijdag
15 mei), klaarstaande bestelling #K voor vrijdag 8 mei (nog te wijzigen).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import ProductOption
from recurring_orders.models import OrderSchedule, ScheduleTemplateLine
from recurring_orders.services.klaarstaande_wijzig import pas_wijziging_toe_op_klaarstaande
from recurring_orders.services.template_edit import InvalidProductForTemplateError
from recurring_orders.services.template_regels import koppel, regels_snapshot
from recurring_orders.services.vaste_bestelling_wijzig import (
    Ritme,
    WijzigUitkomst,
    eerste_levering,
    wijzig_vaste_bestelling,
)
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase


class _Base(_ExtraInOrderBase):
    def _wijzig(self, **kwargs: Any) -> WijzigUitkomst:
        kwargs.setdefault("actor_user", self.user)
        return wijzig_vaste_bestelling(self.schedule, **kwargs)

    def _template(self) -> Any:
        template = OrderSchedule.objects.get(pk=self.schedule.pk).template
        assert template is not None
        return template

    def _klaar_aantal(self) -> int:
        return sum(r.quantity for r in OrderLine.objects.filter(order=self.klaar))


class RegelsOpIdTests(_Base):
    """Bevinding 1: twee regels van hetzelfde product, de juiste verdwijnt."""

    def setUp(self) -> None:
        super().setUp()
        self.gesneden = ProductOption.objects.create(
            product=self.brood, name="Gesneden", price_adjustment=Decimal("0.25")
        )
        self.met_optie = self._template().lines.get()
        self.met_optie.selected_options = [
            {"id": str(self.gesneden.pk), "name": "Gesneden", "price": "0.25"}
        ]
        self.met_optie.save(update_fields=["selected_options"])
        self.kaal = ScheduleTemplateLine.objects.create(
            template=self._template(), product=self.brood, quantity=1, selected_options=[]
        )

    def test_gesneden_regel_weghalen_laat_de_kale_staan(self) -> None:
        uitkomst = self._wijzig(
            regels=[{"line_id": self.kaal.pk, "product_id": self.brood.pk, "quantity": 1}]
        )

        regel = self._template().lines.get()
        self.assertEqual(regel.pk, self.kaal.pk)
        self.assertEqual(regel.selected_options, [])
        self.assertEqual(uitkomst.onderdelen[0], "regels")

    def test_nieuwe_regel_naast_ids_is_kaal(self) -> None:
        self._wijzig(
            regels=[
                {"line_id": self.met_optie.pk, "product_id": self.brood.pk, "quantity": 2},
                {"product_id": self.brood.pk, "quantity": 1},
            ]
        )

        regels = list(self._template().lines.order_by("id"))
        self.assertEqual(regels[0].pk, self.met_optie.pk)
        self.assertEqual(len(regels[0].selected_options), 1)
        self.assertEqual(regels[1].selected_options, [])
        self.assertFalse(ScheduleTemplateLine.objects.filter(pk=self.kaal.pk).exists())

    def test_onbekende_of_verkeerde_regel_weigert(self) -> None:
        with self.assertRaises(InvalidProductForTemplateError):
            self._wijzig(regels=[{"line_id": 999999, "product_id": self.brood.pk, "quantity": 1}])
        with self.assertRaises(InvalidProductForTemplateError):
            self._wijzig(
                regels=[{"line_id": self.kaal.pk, "product_id": self.croissant.pk, "quantity": 1}]
            )
        self.assertEqual(self._template().lines.count(), 2)

    def test_koppel_zonder_ids_per_product_op_volgorde(self) -> None:
        bestaand = regels_snapshot(self._template())
        koppeling = koppel(bestaand, [{"product_id": self.brood.pk, "quantity": 1}])
        self.assertEqual(koppeling[0][0], self.met_optie.pk)


class AfhaalpuntEnRegelsSamenTests(_Base):
    """Bevinding 2: de klaarstaande bestelling draagt alles of niets."""

    def test_afhaalpunt_dicht_op_die_dag_dan_blijft_de_bestelling_helemaal_staan(self) -> None:
        # Vrijdag 8 mei is ISO 5; de winkel is alleen ma t/m do open.
        winkel = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", address="Markt 1", open_days=[1, 2, 3, 4]
        )
        Order.objects.filter(pk=self.klaar.pk).update(pickup_date=date(2026, 5, 8))
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(next_run_date=date(2026, 5, 14))
        self.schedule.refresh_from_db()

        uitkomst = self._wijzig(
            locatie=winkel, regels=[{"product_id": self.brood.pk, "quantity": 3}]
        )

        assert uitkomst.klaarstaande is not None
        self.assertFalse(uitkomst.klaarstaande.toegepast)
        # Leesbare reden, niet de orderpad-tekst over een andere datum kiezen (E2E 3 okt).
        self.assertEqual(uitkomst.klaarstaande.reden, "Winkel is op vrijdag 08 mei dicht of vol")
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.pickup_location_id, self.location.pk)
        self.assertEqual(self._klaar_aantal(), 2)
        self.assertEqual(self._template().pickup_location_id, winkel.pk)
        self.assertEqual(self._template().lines.get().quantity, 3)

    def test_allebei_gelukt(self) -> None:
        winkel = PickupLocation.objects.create(tenant=self.tenant, name="Winkel", address="Markt 1")

        uitkomst = self._wijzig(
            locatie=winkel, regels=[{"product_id": self.brood.pk, "quantity": 3}]
        )

        assert uitkomst.klaarstaande is not None
        self.assertTrue(uitkomst.klaarstaande.toegepast)
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.pickup_location_id, winkel.pk)
        self.assertEqual(self._klaar_aantal(), 3)

    def test_zonder_doel_niets(self) -> None:
        self.assertIsNone(
            pas_wijziging_toe_op_klaarstaande(
                self.schedule,
                None,
                locatie=self.location,
                oud=None,
                nieuw=None,
                actor_user=self.user,
                actor_type="customer",
            )
        )


class LeverdagTests(_Base):
    """Bevinding 3: de mail noemt de echte levering, niet de gevraagde dag."""

    def test_bestelling_in_de_bakkerij_blijft_dan_daarna_niet_volgende_keer(self) -> None:
        Order.objects.filter(pk=self.klaar.pk).update(status="completed")

        uitkomst = self._wijzig(datum=date(2026, 5, 9))

        onderdelen = {v.onderdeel: v for v in uitkomst.veranderingen}
        self.assertNotIn("volgende_keer", onderdelen)
        self.assertIn("daarna", onderdelen)
        self.assertEqual(uitkomst.blijft_staan, self.klaar)

    def test_verhuisde_bestelling_noemt_de_echte_dagen(self) -> None:
        uitkomst = self._wijzig(datum=date(2026, 5, 9))

        rij = [v for v in uitkomst.veranderingen if v.onderdeel == "volgende_keer"][0]
        self.assertEqual((rij.oud, rij.nieuw), (date(2026, 5, 8), date(2026, 5, 9)))


class RitmeEnKlaarstaandeTests(_Base):
    """Bevinding 4: na een ritmewissel geldt de belofte voor #K nog, en de datum wint."""

    def test_ritmewissel_en_regels_raken_de_beloofde_bestelling(self) -> None:
        uitkomst = self._wijzig(
            ritme=Ritme("specific_weekdays", weekday_mask=[3]),
            regels=[{"product_id": self.brood.pk, "quantity": 3}],
        )

        assert uitkomst.klaarstaande is not None
        self.assertTrue(uitkomst.klaarstaande.toegepast)
        self.assertEqual(self._klaar_aantal(), 3)

    def test_onaangeroerde_datum_bij_ritmewissel_verzet_niets(self) -> None:
        """Ronde 2, A: een ritmewissel zonder gekozen dag laat #K op zijn dag (keuze 1a)."""
        self._wijzig(ritme=Ritme("specific_weekdays", weekday_mask=[3]))

        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.pickup_date, date(2026, 5, 8))

    def test_mail_noemt_de_klaarstaande_als_eerste_levering(self) -> None:
        """Ronde 2, B: ritme naar zaterdag; #K op vrijdag 8 mei blijft de eerste levering."""
        uitkomst = self._wijzig(ritme=Ritme("specific_weekdays", weekday_mask=[5]))

        onderdelen = {v.onderdeel: v for v in uitkomst.veranderingen}
        self.assertNotIn("volgende_keer", onderdelen)
        self.assertEqual(eerste_levering(self.schedule), date(2026, 5, 8))


class AltijdOpIdTests(_Base):
    """Ronde 2, C: via wijzig/ is een regel zonder id nieuw, ook als geen enkele een id draagt."""

    def test_weghalen_en_opnieuw_toevoegen_wordt_kaal(self) -> None:
        gesneden = ProductOption.objects.create(
            product=self.brood, name="Gesneden", price_adjustment=Decimal("0.25")
        )
        self._template().lines.update(
            selected_options=[{"id": str(gesneden.pk), "name": "Gesneden", "price": "0.25"}],
        )
        oud_id = self._template().lines.get().pk

        self._wijzig(regels=[{"product_id": self.brood.pk, "quantity": 2}], regels_op_id=True)

        regel = self._template().lines.get()
        self.assertNotEqual(regel.pk, oud_id)
        self.assertEqual(regel.selected_options, [])
