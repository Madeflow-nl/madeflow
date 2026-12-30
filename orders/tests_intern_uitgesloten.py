"""Een interne bestelling duikt nergens op waar geld of klantpost ontstaat.

Eén test per pad. Elk faalt zodra een interne bestelling (eigen verkooppunt) er
toch in terechtkomt. Woensdag 6 mei 2026 is bevroren.
"""

from __future__ import annotations

from datetime import date

from django.core import mail
from django.urls import reverse

from notifications.management.commands.send_review_requests import Command as ReviewCommand
from orders.models import DailyRevenue, Invoice, Order
from orders.services.daily_revenue import generate_daily_revenue, orders_for_day
from orders.services.interne_bestelling import rond_interne_bestellingen_af
from orders.services.order_list_context import _action_orders
from orders.services.order_split import OrderSplitService
from orders.services.order_status import OrderStatusService
from orders.services.pickup_reminder import annotate_effective_date, overdue_cod_orders
from orders.tests_services_interne_bestelling import ZATERDAG, _InternBasis
from orders.views.reports_page import _base_orderline_qs

VANDAAG = date(2026, 5, 6)
ZONDAG = date(2026, 5, 10)


class _Afgerond(_InternBasis):
    def setUp(self) -> None:
        super().setUp()
        self.order = self._maak(ZATERDAG, 4).order
        rond_interne_bestellingen_af(self.tenant, ZONDAG)
        self.order.refresh_from_db()

    def test_is_afgerond(self) -> None:
        self.assertEqual(self.order.status, "completed")


class GeldPadenTests(_Afgerond):
    def test_niet_factureerbaar(self) -> None:
        self.assertNotIn(self.order, Order.objects.billable(self.tenant))

    def test_factuurknop_weigert(self) -> None:
        self.client.force_login(self.user)
        self.client.post(reverse("orders:create_invoice", kwargs={"order_id": self.order.pk}))
        self.order.refresh_from_db()
        self.assertIsNone(self.order.invoice)
        self.assertFalse(Invoice.objects.filter(orders=self.order).exists())

    def test_auto_factuur_ook_met_factuurwens(self) -> None:
        self.order.wants_invoice = True
        self.order.save(update_fields=["wants_invoice"])
        OrderStatusService()._auto_create_invoice(self.order)
        self.order.refresh_from_db()
        self.assertIsNone(self.order.invoice)

    def test_geen_dagomzet(self) -> None:
        dag = self.order.completed_at.date()
        self.assertNotIn(self.order, orders_for_day(self.tenant, dag))
        generate_daily_revenue(self.tenant, dag)
        self.order.refresh_from_db()
        self.assertIsNone(self.order.daily_revenue_id)
        self.assertFalse(DailyRevenue.objects.filter(orders=self.order).exists())

    def test_niet_in_rapportage(self) -> None:
        regels = _base_orderline_qs(self.tenant, date(2026, 5, 1), date(2026, 5, 31))
        self.assertFalse(regels.filter(order=self.order).exists())


class PostEnLijstenTests(_InternBasis):
    def test_geen_reviewverzoek(self) -> None:
        order = self._maak(ZATERDAG, 2).order
        OrderStatusService().transition(order, "completed", via="system")
        geschikt = ReviewCommand()._get_eligible_orders(date(2026, 5, 20), self.tenant)
        self.assertNotIn(order, geschikt)

    def test_klaar_voor_afhalen_stuurt_niets(self) -> None:
        order = self._maak(ZATERDAG, 2).order
        mail.outbox.clear()
        OrderStatusService().transition(order, "ready_pickup", via="system")
        self.assertEqual(mail.outbox, [])

    def test_niet_in_de_kassalijst_afhalen(self) -> None:
        order = self._maak(VANDAAG, 2).order
        lijst, _ = _action_orders(
            Order.objects.all(),
            tenant=self.tenant,
            action_filter="vandaag_afhalen",
            per_post_step="",
        )
        self.assertNotIn(order, lijst)

    def test_niet_als_niet_opgehaald(self) -> None:
        order = self._maak(ZATERDAG, 2).order
        OrderStatusService().transition(order, "ready_pickup", via="system")
        qs = annotate_effective_date(Order.objects.for_tenant(self.tenant))
        self.assertNotIn(order, overdue_cod_orders(qs, today=ZONDAG))


class SplitsenTests(_InternBasis):
    """Splitsen zou deelbestellingen met klantgedrag geven; de service weigert, ook via de API."""

    def setUp(self) -> None:
        super().setUp()
        self.order = self._maak(ZATERDAG, 4).order
        self.regel = self.order.lines.get()
        self.verdeling = {self.regel.pk: {"1": 2, "2": 2}}
        # De split-checks kijken naar date.today(), niet naar de bevroren klok: neem een vaste
        # dag ver in de toekomst.
        later = date(2030, 1, 9).isoformat()
        self.dagen: dict[str, str | None] = {"1": later, "2": later}

    def _geen_kinderen(self) -> None:
        self.assertFalse(Order.objects.filter(split_parent=self.order).exists())
        self.order.refresh_from_db()
        self.assertFalse(self.order.is_split_parent)

    def test_validatie_weigert(self) -> None:
        uitslag = OrderSplitService().validate_split_allocation(
            self.order, 2, self.verdeling, self.dagen
        )
        self.assertFalse(uitslag["valid"])
        self.assertIn("interne bestelling", uitslag["errors"][0])

    def test_uitvoeren_weigert(self) -> None:
        mail.outbox.clear()
        uitslag = OrderSplitService().execute_split(
            self.order, 2, self.verdeling, self.dagen, actor=self.user
        )
        self.assertFalse(uitslag["split_ok"])
        self.assertIn("interne bestelling", uitslag["errors"][0])
        self._geen_kinderen()
        self.assertEqual(mail.outbox, [])

    def test_api_weigert(self) -> None:
        self.client.force_login(self.user)
        payload = {
            "child_count": 2,
            "allocations": {str(self.regel.pk): {"1": 2, "2": 2}},
            "child_pickup_dates": self.dagen,
        }
        for naam in ("orders:api_split_preview", "orders:api_split_execute"):
            with self.subTest(naam):
                antwoord = self.client.post(
                    reverse(naam, kwargs={"order_id": self.order.pk}),
                    payload,
                    content_type="application/json",
                )
                inhoud = antwoord.json()
                # Preview geeft altijd 200 met valid=False; execute geeft 400.
                self.assertFalse(inhoud.get("split_ok", inhoud.get("valid")), inhoud)
                self.assertIn("interne bestelling", inhoud["errors"][0])
        self._geen_kinderen()
