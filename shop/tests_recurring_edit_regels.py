"""Bewerkstand in Mijn herhalingen toont opties en tekst van de vaste regels (COMMIT_06).

Wijzig gaat sinds PLAN_HERHALING_WIJZIGEN_BAKKER in één call naar
`POST /api/order-schedules/<id>/wijzig/` (static/js/webshop/recurring_edit.js); de
regels in de bewerkstand dragen nu hun opties en tekst als leesbare regel mee.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import Product, ProductOption, ProductPrice
from recurring_orders.services import create_schedule

PAGINA = "/account/bestellingen/"


@override_settings(ROOT_URLCONF="shop.urls")
class BewerkstandRegelsTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        klant_user = User.objects.create_user(username="klantregels", password="pw")
        CustomerAccount.objects.create(
            user=klant_user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        self.klant_client = Client()
        self.klant_client.force_login(klant_user)
        locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1, 1234 AB Teststad"
        )
        self.brood = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            vat_category=self.vat_laag,
            is_active=True,
            allows_custom_text=True,
        )
        ProductPrice.objects.create(
            product=self.brood, category=self.price_category, price=Decimal("5.00")
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
            pickup_location=locatie,
        )
        OrderLine.objects.create(
            order=order,
            product=self.brood,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )
        self.schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=False,
        )

    def _regels(self) -> list[dict[str, object]]:
        response = self.klant_client.get(PAGINA)
        self.assertEqual(response.status_code, 200)
        gevonden = re.search(
            rf'<script id="rec-init-{self.schedule.pk}"[^>]*>(.*?)</script>',
            response.content.decode(),
            re.S,
        )
        assert gevonden is not None
        return json.loads(gevonden.group(1))  # type: ignore[no-any-return]

    def test_opties_en_tekst_als_leesbare_regel(self) -> None:
        optie = ProductOption.objects.create(
            product=self.brood, name="Gesneden", price_adjustment=Decimal("0.25")
        )
        self.schedule.refresh_from_db()
        template = self.schedule.template
        assert template is not None
        template.lines.update(
            selected_options=[{"id": str(optie.pk), "name": "Gesneden", "price": "0.25"}],
            custom_text="Voor Els",
        )

        self.assertEqual(self._regels()[0]["extra"], "Gesneden, tekst: Voor Els")

    def test_zonder_opties_geen_extra(self) -> None:
        self.assertEqual(self._regels()[0]["extra"], "")

    def test_kaart_noemt_optie_en_bewerkstand_rekent_met_toeslag(self) -> None:
        """E2E 3 okt: kaart zonder optienaam, bewerkstand zonder optietoeslag."""
        optie = ProductOption.objects.create(
            product=self.brood, name="Gesneden", price_adjustment=Decimal("1.00")
        )
        self.schedule.refresh_from_db()
        template = self.schedule.template
        assert template is not None
        template.lines.update(
            selected_options=[{"id": str(optie.pk), "name": "Gesneden", "price": "1.00"}]
        )

        html = self.klant_client.get(PAGINA).content.decode()
        regel = self._regels()[0]

        self.assertIn('<span class="rec-edit-extra">Gesneden</span>', html)
        # 5,00 + 1,00 optie, incl 9% btw: 6,54 per stuk (zelfde bron als de kaart).
        self.assertEqual(regel["unit_price_eur"], "6.54")
