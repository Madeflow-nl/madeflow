"""De kaart in Mijn herhalingen met eenmalige extra's."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import TenantStaff
from core.models.audit_log import ActorType
from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import Product, ProductPrice
from recurring_orders.models import OrderSchedule, ScheduleExtraLine, ScheduleOrderLink

PAGINA = "/account/bestellingen/"


@override_settings(ROOT_URLCONF="shop.urls")
class RecurringExtraCardTests(MadeFlowTestCase):
    """Wat de klant op zijn kaart ziet zodra hij eenmalig iets heeft klaargezet."""

    def setUp(self) -> None:
        super().setUp()
        self.klant_user = User.objects.create_user(username="klantkaart", password="pw")
        TenantStaff.objects.filter(user=self.klant_user).delete()
        CustomerAccount.objects.create(
            user=self.klant_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.klant_client = Client()
        self.klant_client.login(username="klantkaart", password="pw")

        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1, 1234 AB Teststad"
        )
        self.brood = self._product("Brood", Decimal("5.00"))
        self.croissant = self._product("Croissant", Decimal("2.00"))
        template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=template_order,
            product=self.brood,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )
        from recurring_orders.services import create_schedule

        self.schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=False,
        )
        self.schedule.refresh_from_db()

    def _product(self, naam: str, prijs: Decimal) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(product=product, category=self.price_category, price=prijs)
        return product

    def _extra(self, product: Product, aantal: int = 1) -> ScheduleExtraLine:
        return ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=product,
            quantity=aantal,
            created_by_actor=ActorType.CUSTOMER,
        )

    def _html(self) -> str:
        response = self.klant_client.get(PAGINA)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_actieve_kaart_toont_de_knop_en_geen_blok(self) -> None:
        html = self._html()
        self.assertIn('@click="openExtraPicker()"', html)
        self.assertNotIn("Volgende keer extra (eenmalig)", html)

    def test_blok_toont_product_aantal_en_bedrag(self) -> None:
        self._extra(self.croissant, 2)

        html = self._html()

        self.assertIn("Extra voor ", html)
        self.assertIn(" (eenmalig)</p>", html)
        self.assertIn("Croissant", html)
        self.assertIn("2&times;", html)
        # 2x 2,00 excl wordt 4,36 incl btw, net als in de mail en de API.
        self.assertIn("4,36", html)

    def test_bedrag_van_de_volgende_keer_is_template_plus_extra(self) -> None:
        self._extra(self.croissant, 1)

        html = self._html()

        # Template 2x 5,00 excl = 10,90 incl, plus 2,18 eenmalig.
        self.assertIn(": €\u00a013,08, waarvan €\u00a02,18 eenmalig", html)
        self.assertIn('aria-label="Verwijder Croissant uit ', html)

    def test_al_gemaakte_bestelling_zegt_dat_het_de_keer_erna_wordt(self) -> None:
        # Sinds 29 sep: alleen een bestelling die vastligt stuurt de extra naar de
        # keer erna (state C); een die nog te wijzigen is neemt hem zelf op (B).
        run_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            status="completed",
            total=Decimal("10.00"),
        )
        ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=run_order, run_date=self.schedule.next_run_date
        )

        html = self._html()

        self.assertIn("ligt vast.</strong>", html)
        self.assertIn("Wat je nu eenmalig toevoegt, komt in je bestelling van", html)

    def test_wachtende_afspraak_krijgt_uitleg_in_plaats_van_de_knop(self) -> None:
        self.schedule.is_active = False
        self.schedule.awaiting_confirmation = True
        self.schedule.save(update_fields=["is_active", "awaiting_confirmation"])

        html = self._html()

        self.assertIn("zodra je deze vaste bestelling hebt bevestigd", html)
        # De knop is weg; de kop van de kiezer-modal draagt dezelfde tekst en blijft staan.
        self.assertNotIn('@click="openExtraPicker()"', html)

    def test_verbruikte_extra_verdwijnt_van_de_kaart(self) -> None:
        extra = self._extra(self.croissant, 1)
        run_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("12.00"),
        )
        extra.consumed_at = timezone.now()
        extra.consumed_order = run_order
        extra.save(update_fields=["consumed_at", "consumed_order"])

        html = self._html()

        self.assertNotIn("Volgende keer extra (eenmalig)", html)

    def test_kaart_van_een_andere_klant_komt_niet_op_de_pagina(self) -> None:
        from customers.models import Customer

        andere_klant = Customer.objects.create(
            tenant=self.tenant, name="Andere", email="andere@example.com"
        )
        ander_order = Order.objects.create(
            tenant=self.tenant,
            customer=andere_klant,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
            pickup_location=self.location,
        )
        ander_schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=andere_klant,
            template_order=ander_order,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate(),
            created_by_tenant=True,
        )
        ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=ander_schedule,
            product=self.croissant,
            quantity=5,
            created_by_actor=ActorType.CUSTOMER,
        )

        html = self._html()

        self.assertNotIn("5&times;", html)
        self.assertNotIn(f"recurringExtra({ander_schedule.id})", html)

    def test_de_kiezer_staat_in_eenmalig_modus_op_de_pagina(self) -> None:
        html = self._html()
        self.assertIn("Eenmalig erbij voor ", html)
        self.assertIn("Kies een product; het komt in je bestelling van ", html)
        self.assertIn(f"recurringExtra({self.schedule.id})", html)
