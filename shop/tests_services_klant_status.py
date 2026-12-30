"""Klant-statuslabel (PLAN_HERHAALBESTELLING_BEGRIJPELIJK stap 0).

FIXED_NOW woensdag 6 mei 2026 12:00. Bakkerij-cutoff 18:00, 1 dag vooraf.
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import override_settings
from django.utils import timezone, translation

from accounts.models import CustomerAccount
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from shop.services.klant_status import (
    GEPLAND,
    klant_statuslabel,
    moment_tekst,
    moment_tekst_taal,
)


class KlantStatuslabelTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 1
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])

    def _order(self, status: str = "processing", **extra: Any) -> Order:
        velden: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": status,
            "payment_method": "on_account",
            "order_date": timezone.now(),
            "total": Decimal("10.00"),
            "fulfilment_type": "pickup",
            "pickup_date": date(2026, 5, 9),
        }
        velden.update(extra)
        return Order.objects.create(**velden)

    def test_processing_voor_de_deadline_noemt_tot_wanneer(self) -> None:
        self.assertEqual(
            klant_statuslabel(self._order()), "Besteld, wijzigen kan tot vr 8 mei 18:00"
        )

    def test_processing_na_de_deadline_ligt_vast(self) -> None:
        order = self._order(pickup_date=date(2026, 5, 6))
        self.assertEqual(klant_statuslabel(order), "Ligt vast")

    def test_precies_op_de_deadline_ligt_vast(self) -> None:
        order = self._order()
        grens = timezone.make_aware(datetime(2026, 5, 8, 18, 0))
        self.assertEqual(klant_statuslabel(order, now=grens), "Ligt vast")

    def test_bezorging_gebruikt_de_bezorgdag(self) -> None:
        order = self._order(
            fulfilment_type="delivery", pickup_date=None, delivery_date=date(2026, 5, 9)
        )
        self.assertEqual(klant_statuslabel(order), "Besteld, wijzigen kan tot vr 8 mei 18:00")

    def test_klant_met_langere_besteltijd_ziet_de_strengste_grens(self) -> None:
        self.price_category.order_cutoff_days = 2
        self.price_category.save(update_fields=["order_cutoff_days"])
        self.customer.price_category = self.price_category
        self.customer.save(update_fields=["price_category"])
        self.assertEqual(
            klant_statuslabel(self._order()), "Besteld, wijzigen kan tot do 7 mei 18:00"
        )

    def test_zonder_cutoff_tijd_geen_verzonnen_datum(self) -> None:
        self.tenant.cutoff_time = None
        self.tenant.save(update_fields=["cutoff_time"])
        self.assertEqual(klant_statuslabel(self._order()), "Besteld")

    def test_zonder_leverdag_geen_verzonnen_datum(self) -> None:
        self.assertEqual(klant_statuslabel(self._order(pickup_date=None)), "Besteld")

    def test_vaste_standen(self) -> None:
        verwacht = {
            "pending": "Wacht op betaling",
            "ready_pickup": "Klaar om op te halen",
            "ready_shipping": "Klaar voor bezorging",
            "cancelled": "Geannuleerd",
            "refunded": "Terugbetaald",
            "failed": "Betaling mislukt",
        }
        for status, label in verwacht.items():
            with self.subTest(status=status):
                self.assertEqual(klant_statuslabel(self._order(status)), label)

    def test_afgerond_afhalen_is_opgehaald(self) -> None:
        self.assertEqual(klant_statuslabel(self._order("completed")), "Opgehaald")

    def test_afgerond_bezorgen_is_bezorgd(self) -> None:
        order = self._order(
            "completed",
            fulfilment_type="delivery",
            pickup_date=None,
            delivery_date=date(2026, 5, 4),
        )
        self.assertEqual(klant_statuslabel(order), "Bezorgd")

    def test_nooit_het_bakkerswoord(self) -> None:
        for status, _ in Order.STATUS_CHOICES:
            with self.subTest(status=status):
                self.assertNotEqual(klant_statuslabel(self._order(status)), "In behandeling")

    def test_moment_tekst_is_kort_en_lokaal(self) -> None:
        moment = timezone.make_aware(datetime(2026, 10, 9, 12, 0))
        self.assertEqual(moment_tekst(moment), "vr 9 okt 12:00")

    def test_gepland_label(self) -> None:
        self.assertEqual(GEPLAND, "Gepland")


@override_settings(ROOT_URLCONF="shop.urls")
class KlantStatuslabelOpDePaginaTests(FrozenTimeMixin, MadeFlowTestCase):
    """Mijn bestellingen toont het klantlabel, niet "In behandeling"."""

    def test_bestellingen_toont_klantlabel(self) -> None:
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 1
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
        klant_user = User.objects.create_user(username="klant@test.nl", password="testpass123")
        CustomerAccount.objects.create(
            user=klant_user, customer=self.customer, tenant=self.tenant, is_active=True
        )
        locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij centrum", type="shop", is_active=True
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 9),
            pickup_location=locatie,
        )
        self.client.force_login(klant_user)
        response = self.client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Besteld, wijzigen kan tot vr 8 mei 18:00")
        self.assertNotContains(response, "In behandeling")


@override_settings(ROOT_URLCONF="shop.urls")
class OrderkaartVasteBestellingTests(FrozenTimeMixin, MadeFlowTestCase):
    """De kaart herkent een bestelling uit de vaste bestelling (E2E 4 okt, bestond al)."""

    def setUp(self) -> None:
        super().setUp()
        from recurring_orders.models import OrderSchedule, ScheduleOrderLink

        klant_user = User.objects.create_user(username="kaart@test.nl", password="pw")
        CustomerAccount.objects.create(
            user=klant_user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
        )
        locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop", is_active=True
        )
        velden: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "payment_method": "on_account",
            "order_date": timezone.now(),
            "total": Decimal("10.00"),
            "fulfilment_type": "pickup",
            "pickup_location": locatie,
        }
        self.vast = Order.objects.create(pickup_date=date(2026, 5, 9), **velden)
        self.los = Order.objects.create(pickup_date=date(2026, 5, 10), **velden)
        schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.vast,
            frequency="weekly",
            start_date=date(2026, 5, 9),
            next_run_date=date(2026, 5, 16),
            created_by_tenant=True,
        )
        ScheduleOrderLink.objects.create(
            schedule=schedule, order=self.vast, run_date=date(2026, 5, 9)
        )
        self.client.force_login(klant_user)

    def _kaart(self, order: Order) -> str:
        html = self.client.get("/account/bestellingen/").content.decode()
        start = html.index(f"Bestelling {order.order_number}")
        return html[start : html.index("</article>", start)]

    def test_bestelling_uit_vaste_bestelling_heeft_chip_en_geen_herhaal_knop(self) -> None:
        kaart = self._kaart(self.vast)
        self.assertIn(">Vaste bestelling</span>", kaart)
        self.assertNotIn("?herhalen=1", kaart)

    def test_losse_bestelling_heeft_geen_chip_maar_wel_herhaal_knop(self) -> None:
        kaart = self._kaart(self.los)
        self.assertNotIn(">Vaste bestelling</span>", kaart)
        self.assertIn("?herhalen=1", kaart)


class KlantStatusPostTests(MadeFlowTestCase):
    """Post-order na de eerste scan heet "Onderweg"; gewone bezorging ongewijzigd."""

    def test_onderweg_bij_post(self) -> None:
        from decimal import Decimal

        from django.utils import timezone

        from orders.models import Order

        def order(methode: str) -> Order:
            return Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                fulfilment_type="delivery",
                shipping_method=methode,
                status="ready_shipping",
                order_date=timezone.now(),
                total=Decimal("1"),
            )

        self.assertEqual(klant_statuslabel(order("pakket")), "Onderweg")
        self.assertEqual(klant_statuslabel(order("")), "Klaar voor bezorging")

    def test_moment_tekst_taal_volgt_de_actieve_taal_en_nl_blijft_gelijk(self) -> None:
        moment = timezone.make_aware(datetime(2026, 5, 8, 18, 0))
        verwacht = {
            "nl": moment_tekst(moment),
            "en": "Fri 8 May 18:00",
            "de": "Fr 8. Mai 18:00",
            "fr": "ven 8 mai 18:00",
            "xx": moment_tekst(moment),
        }
        for taal, tekst in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(moment_tekst_taal(moment), tekst)
                self.assertEqual(moment_tekst(moment), verwacht["nl"])  # mails: altijd NL
