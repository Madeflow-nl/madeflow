"""Interne bestelling voor een eigen verkooppunt: bakken zonder omzet.

Woensdag 6 mei 2026 is bevroren (na het vastlegmoment van 06:00): donderdag en
vrijdag liggen vast, zaterdag niet.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest import mock

from django.core import mail

from core.models import ActivityLog
from orders.models import Order, OrderCreatedVia, PickupLocation
from orders.services.interne_bestelling import (
    REDEN,
    herbereken_regels,
    intern_blijft_nul,
    maak_interne_bestelling,
    rond_interne_bestellingen_af,
)
from orders.services.order_create import OrderLineInput
from orders.services.order_edit import OrderEditService
from production.services.order_scope import relevant_production_order_lines
from products.models import ProductPrice
from products.services.availability import get_availability
from products.tests.test_services_prepared_layer import VRIJDAG, _Base

ZATERDAG = date(2026, 5, 9)
ZONDAG = date(2026, 5, 10)


class _InternBasis(_Base):
    def setUp(self) -> None:
        super().setUp()
        self.brood.vat_category = self.vat_laag
        self.brood.save(update_fields=["vat_category"])
        ProductPrice.objects.create(
            product=self.brood, category=self.price_category, price=Decimal("3.50")
        )
        self.punt = PickupLocation.objects.create(
            tenant=self.tenant, name="Markt Teststad", is_eigen_verkooppunt=True
        )

    def _maak(self, dag: date, aantal: int, punt: PickupLocation | None = None):  # type: ignore[no-untyped-def]
        return maak_interne_bestelling(
            self.tenant,
            punt or self.punt,
            dag,
            [OrderLineInput(product_id=self.brood.pk, quantity=aantal)],
            self.user,
        )


class InterneBestellingTests(_InternBasis):
    def test_prijs_nul_en_geen_omzet(self) -> None:
        order = self._maak(ZATERDAG, 5).order

        self.assertEqual(order.total, Decimal("0.00"))
        self.assertEqual(order.total_tax, Decimal("0.00"))
        regel = order.lines.get()
        self.assertEqual((regel.quantity, regel.unit_price, regel.total_price), (5, 0, 0))
        self.assertEqual(order.no_revenue.reason_label, REDEN)
        self.assertEqual(order.created_via, OrderCreatedVia.INTERN)
        self.assertTrue(order.is_intern)
        self.assertEqual(order.customer.eigen_verkooppunt, self.punt)
        self.assertEqual(order.pickup_location, self.punt)

    def test_geen_mail(self) -> None:
        mail.outbox.clear()
        self._maak(ZATERDAG, 5)
        self.assertEqual(mail.outbox, [])

    def test_telt_in_de_productie(self) -> None:
        order = self._maak(ZATERDAG, 5).order
        regels = relevant_production_order_lines(
            tenant=self.tenant, date_from=ZATERDAG, date_to=ZATERDAG
        )
        self.assertIn(order.lines.get().pk, set(regels.values_list("pk", flat=True)))

    def test_telt_in_de_limiet(self) -> None:
        self.brood.daily_capacity = 10
        self.brood.save(update_fields=["daily_capacity"])

        self._maak(ZATERDAG, 4)

        self.assertEqual(get_availability(self.brood, ZATERDAG, self.tenant), 6)

    def test_boven_de_limiet_gaat_door_met_log(self) -> None:
        self.brood.daily_capacity = 5
        self.brood.save(update_fields=["daily_capacity"])

        uit = self._maak(ZATERDAG, 8)

        self.assertEqual(uit.order.lines.get().quantity, 8)
        self.assertEqual(uit.boven_limiet, {self.brood.pk: 3})
        self.assertEqual(uit.buiten_deeg, {})
        self.assertTrue(
            ActivityLog.objects.filter(
                action="capacity_override_used", target_id=uit.order.pk
            ).exists()
        )
        self.assertEqual(get_availability(self.brood, ZATERDAG, self.tenant), 0)


class DeegVastTests(_InternBasis):
    """Na het vastleggen: eerst de winkel-extra, de rest moet de bakker erbij bakken."""

    def setUp(self) -> None:
        super().setUp()
        self._voorbeeld()  # vrijdag 14 besteld + 6 extra, donderdag leent 2
        webshop = get_availability(self.brood, VRIJDAG, self.tenant)  # legt vast
        assert webshop is not None
        self.webshop: int = webshop

    def test_past_in_de_winkel_extra(self) -> None:
        uit = self._maak(VRIJDAG, self.webshop)
        self.assertEqual(uit.buiten_deeg, {})
        self.assertEqual(get_availability(self.brood, VRIJDAG, self.tenant), 0)

    def test_wat_niet_past_staat_als_buiten_deeg(self) -> None:
        uit = self._maak(VRIJDAG, self.webshop + 3)

        self.assertEqual(uit.buiten_deeg, {self.brood.pk: 3})
        self.assertEqual(uit.boven_limiet, {})
        self.assertEqual(uit.order.lines.get().quantity, self.webshop + 3)
        self.assertEqual(get_availability(self.brood, VRIJDAG, self.tenant), 0)


class WeigerTests(_InternBasis):
    def test_punt_van_andere_bakkerij(self) -> None:
        vreemd = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Markt Elders", is_eigen_verkooppunt=True
        )
        with self.assertRaises(ValueError):
            self._maak(ZATERDAG, 1, punt=vreemd)
        self.assertFalse(Order.objects.filter(created_via=OrderCreatedVia.INTERN).exists())

    def test_gewone_locatie(self) -> None:
        gewoon = PickupLocation.objects.create(tenant=self.tenant, name="Afhaalpunt")
        with self.assertRaises(ValueError):
            self._maak(ZATERDAG, 1, punt=gewoon)
        self.assertFalse(Order.objects.filter(created_via=OrderCreatedVia.INTERN).exists())

    def test_fout_bij_geen_omzet_rolt_alles_terug(self) -> None:
        with (
            mock.patch(
                "orders.services.interne_bestelling.OrderNoRevenue.objects.create",
                side_effect=RuntimeError("stuk"),
            ),
            self.assertRaises(RuntimeError),
        ):
            self._maak(ZATERDAG, 2)
        self.assertFalse(Order.objects.filter(created_via=OrderCreatedVia.INTERN).exists())


class AfrondenTests(_InternBasis):
    """Na de afhaaldag op afgerond, via de gewone statusovergang; klanten niet."""

    def test_alleen_na_de_afhaaldag(self) -> None:
        order = self._maak(ZATERDAG, 2).order
        self.assertEqual(rond_interne_bestellingen_af(self.tenant, ZATERDAG), 0)
        self.assertEqual(rond_interne_bestellingen_af(self.tenant, ZONDAG), 1)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")

    def test_klantbestelling_blijft_staan(self) -> None:
        klant = self._bestel(ZATERDAG, 2)
        rond_interne_bestellingen_af(self.tenant, ZONDAG)
        klant.refresh_from_db()
        self.assertEqual(klant.status, "processing")


class BlijftNulTests(_InternBasis):
    """``intern_blijft_nul``: bewerken op de bestelpagina geeft een interne bestelling geen omzet."""

    def test_prijs_na_bewerken_terug_op_nul(self) -> None:
        order = self._maak(ZATERDAG, 3).order
        with intern_blijft_nul(order):
            order.lines.update(unit_price=Decimal("3.21"), total_price=Decimal("9.63"))
        order.refresh_from_db()
        self.assertEqual(order.lines.get().total_price, Decimal("0.00"))
        self.assertEqual(order.total, Decimal("0.00"))

    def test_klantbestelling_ongemoeid(self) -> None:
        order = self._maak(ZATERDAG, 3).order
        Order.objects.filter(pk=order.pk).update(created_via=OrderCreatedVia.STAFF_BACKOFFICE)
        order.refresh_from_db()
        with intern_blijft_nul(order):
            order.lines.update(total_price=Decimal("9.63"))
        self.assertEqual(order.lines.get().total_price, Decimal("9.63"))

    def test_regel_erbij_via_de_service_blijft_nul(self) -> None:
        """Koude blik 18 dec, punt 3: agent, kassa en bestelpagina gaan allemaal via de service."""
        order = self._maak(ZATERDAG, 3).order
        OrderEditService().add_order_line(order, self.brood.pk, 2, force=True)
        order.refresh_from_db()
        self.assertEqual(order.total, Decimal("0.00"))
        self.assertEqual({r.total_price for r in order.lines.all()}, {Decimal("0.00")})

    def test_herbereken_regels_zet_intern_en_de_regel_op_nul(self) -> None:
        order = self._maak(ZATERDAG, 3).order
        regel = order.lines.get()
        order.lines.update(unit_price=Decimal("3.50"), total_price=Decimal("10.50"))
        regel.total_price = Decimal("10.50")
        herbereken_regels(order, regel)
        order.refresh_from_db()
        self.assertEqual((regel.total_price, order.total), (Decimal("0.00"), Decimal("0.00")))

    def test_regels_bijwerken_met_prijs_blijft_nul(self) -> None:
        order = self._maak(ZATERDAG, 3).order
        regel = order.lines.get()
        OrderEditService().update_order_lines(
            order, [{"line_id": regel.pk, "quantity": 4, "price": Decimal("3.50")}], force=True
        )
        order.refresh_from_db()
        regel.refresh_from_db()
        self.assertEqual((regel.quantity, regel.total_price), (4, Decimal("0.00")))
        self.assertEqual(order.total, Decimal("0.00"))

    def test_klantbestelling_houdt_haar_prijs_via_de_service(self) -> None:
        order = self._maak(ZATERDAG, 3).order
        Order.objects.filter(pk=order.pk).update(created_via=OrderCreatedVia.STAFF_BACKOFFICE)
        order.refresh_from_db()
        OrderEditService().add_order_line(order, self.brood.pk, 2, force=True)
        order.refresh_from_db()
        self.assertGreater(order.total, Decimal("0.00"))

    def test_fout_in_het_blok_laat_niets_achter(self) -> None:
        order = self._maak(ZATERDAG, 3).order
        with self.assertRaises(RuntimeError), intern_blijft_nul(order):
            order.lines.update(total_price=Decimal("9.63"))
            raise RuntimeError
        self.assertEqual(order.lines.get().total_price, Decimal("0.00"))
