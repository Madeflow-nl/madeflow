"""Mail "Je bestelling van ... staat klaar" (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_05).

FIXED_NOW woensdag 6 mei 2026 12:00. Afhaal za 9 mei, bakkerij-cutoff 18:00 met 1 dag.
"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from notifications.context.vaste_bestelling_klaar import (
    build_vaste_bestelling_klaar_context,
    ritme_tekst,
)
from notifications.email_queue._renderers import render_auto_recurring_order_created
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import Product, ProductPrice
from recurring_orders.models import OrderSchedule


class _KlaarBase(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 1
        self.tenant.domain = "bakkerij.test"
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days", "domain"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1"
        )
        product = Product.objects.create(
            tenant=self.tenant, name="Desem", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("5.00")
        )
        self.order = self._order(self.customer, product)
        self.schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.order,
            frequency="weekly",
            start_date=date(2026, 5, 9),
            next_run_date=date(2026, 5, 16),
            created_by_tenant=True,
        )

    def _order(self, customer: Customer, product: Product) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 9),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _render(self) -> tuple[str, str]:
        subject, html, _plain, _from = render_auto_recurring_order_created(
            self.tenant.id, {"order_id": self.order.id, "schedule_id": self.schedule.id}
        )
        return subject, " ".join(html.split())


class KlaarMailTests(_KlaarBase):
    def test_onderwerp(self) -> None:
        subject, _ = self._render()
        self.assertEqual(subject, "Je bestelling van za 9 mei staat klaar")

    def test_tekst_ordernummer_deadline_en_ritme(self) -> None:
        _, html = self._render()
        self.assertIn(f"staat klaar (bestelling {self.order.order_number})", html)
        self.assertIn("Iets erbij of eraf kan tot vr 8 mei 18:00.", html)
        self.assertIn("Dit is één keer uit je vaste bestelling, elke zaterdag.", html)
        self.assertNotIn("Herhaling:", html)
        self.assertNotIn("ingepland", html)

    def test_knoppen(self) -> None:
        _, html = self._render()
        self.assertIn(
            f'href="https://bakkerij.test/account/bestellingen/{self.order.id}/wijzig/"', html
        )
        self.assertIn("Bekijk deze bestelling", html)
        self.assertIn('href="https://bakkerij.test/account/bestellingen/#vaste-bestelling"', html)
        self.assertIn("Je vaste bestelling beheren", html)

    def test_zonder_cutoff_geen_verzonnen_deadline(self) -> None:
        self.tenant.cutoff_time = None
        self.tenant.save(update_fields=["cutoff_time"])
        context = build_vaste_bestelling_klaar_context(self.order, self.schedule)
        self.assertEqual(context["wijzigen_tot_tekst"], "")
        _, html = self._render()
        self.assertNotIn("Iets erbij of eraf kan tot", html)

    def test_voorbije_deadline_niet_beloven(self) -> None:
        self.order.pickup_date = date(2026, 5, 6)
        self.order.save(update_fields=["pickup_date"])
        _, html = self._render()
        self.assertNotIn("Iets erbij of eraf kan tot", html)


class RitmeTekstTests(_KlaarBase):
    def test_ritmes(self) -> None:
        zaterdag = date(2026, 5, 9)
        gevallen: list[tuple[dict[str, Any], str]] = [
            ({"frequency": "weekly"}, "elke zaterdag"),
            ({"frequency": "biweekly"}, "om de week op zaterdag"),
            ({"frequency": "monthly"}, "elke maand"),
            ({"frequency": "custom_interval", "interval_days": 10}, "elke 10 dagen"),
            (
                {"frequency": "specific_weekdays", "weekday_mask": [1, 5]},
                "elke dinsdag en zaterdag",
            ),
            ({"frequency": "specific_weekdays", "weekday_mask": [5]}, "elke zaterdag"),
            (
                {"frequency": "specific_weekdays", "weekday_mask": [0, 2, 4]},
                "elke maandag, woensdag en vrijdag",
            ),
            ({"frequency": "custom_interval", "interval_days": 1}, "elke dag"),
        ]
        for velden, verwacht in gevallen:
            with self.subTest(velden=velden):
                for veld, waarde in velden.items():
                    setattr(self.schedule, veld, waarde)
                self.assertEqual(ritme_tekst(self.schedule, zaterdag), verwacht)

    def test_zonder_dag_geen_verzonnen_dag(self) -> None:
        self.assertEqual(ritme_tekst(self.schedule, None), "op vaste momenten")


@override_settings(ROOT_URLCONF="shop.urls")
class MaillinkToegangTests(_KlaarBase):
    """De knop opent alleen de eigen bestelling (bestaande order_edit-toegang)."""

    def test_andere_klant_krijgt_404(self) -> None:
        ander = Customer.objects.create(tenant=self.tenant, name="Ander", email="ander@x.nl")
        user = User.objects.create_user(username="ander@x.nl", password="pw")
        CustomerAccount.objects.create(
            user=user, customer=ander, tenant=self.tenant, is_active=True
        )
        client = Client()
        client.force_login(user)
        response = client.get(f"/account/bestellingen/{self.order.id}/wijzig/")
        self.assertEqual(response.status_code, 404)


class InPlaatsVanTests(_KlaarBase):
    """Een levering die de klant naar een andere dag zette (PLAN_LEVERING_ANDERE_DAG COMMIT_6)."""

    def _link(self, run_date: date) -> None:
        from recurring_orders.models import ScheduleOrderLink

        ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=self.order, run_date=run_date
        )

    def test_verzette_levering_noemt_de_oude_dag_in_vier_talen(self) -> None:
        from notifications.email_queue.render_language import presentatietaal

        self._link(date(2026, 5, 16))
        verwacht = {
            "nl": "Deze levering komt in plaats van za 16 mei.",
            "en": "This delivery replaces the one on Sat 16 May.",
            "de": "Diese Lieferung ersetzt die vom Sa 16. Mai.",
            "fr": "Cette livraison remplace celle du sam 16 mai.",
        }
        for taal, zin in verwacht.items():
            with self.subTest(taal=taal), presentatietaal(taal):
                _s, html, _p, _f = render_auto_recurring_order_created(
                    self.tenant.id, {"order_id": self.order.id, "schedule_id": self.schedule.id}
                )
                self.assertIn(zin, " ".join(html.split()))

    def test_gewone_levering_zonder_zin(self) -> None:
        self._link(date(2026, 5, 9))
        _, html = self._render()
        self.assertNotIn("in plaats van", html)
        self.assertEqual(
            build_vaste_bestelling_klaar_context(self.order, self.schedule)["in_plaats_van"], ""
        )

    def test_zonder_link_geen_zin(self) -> None:
        self.assertEqual(
            build_vaste_bestelling_klaar_context(self.order, self.schedule)["in_plaats_van"], ""
        )
