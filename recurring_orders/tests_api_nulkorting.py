"""Herhalingen-API voor een klant met 100% korting (buitendeur, ADR-0002 regel 2).

De klant zonder rekening-vinkje maakt zelf een vaste bestelling zonder incasso
(201, op rekening, geen machtiging). Kiest hij toch incasso of een andere
betaalwijze, dan een nette 400 in plaats van een machtiging die nooit bevestigd
kan worden.

Zie ``docs/features/vaste-bestelling-zelf-regelen.md``.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import TenantStaff
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from payments.models import DirectDebitMandate
from products.models import Product, ProductOption, ProductPrice
from recurring_orders.models import OrderSchedule
from recurring_orders.services.self_start import REASON_NIETS_TE_BETALEN

ENDPOINT = "/api/order-schedules/"
_CLIENT = "payments.services_direct_debit.MollieClient"
_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"


class NulklantApiTests(FrozenTimeMixin, TwoTenantTestCase):
    """Een ingelogde klant met 100% korting en zonder rekening-vinkje."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        self.customer.email = "nul@example.com"
        self.customer.save(update_fields=["email"])
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(is_active=False)
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=False,
            discount_percentage=Decimal("100.00"),
        )
        self.client.force_login(self.user)
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1, 1234 AB Teststad"
        )
        self.template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("0.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 1),
            pickup_location=self.location,
        )
        patcher = patch(_CLIENT)
        mock_client = patcher.start()
        client = MagicMock()
        client.methods.list.return_value = [MagicMock(id="ideal"), MagicMock(id="directdebit")]
        mock_client.return_value = client
        self.addCleanup(patcher.stop)

    def _post(self, client: Client | None = None, host: str = "", **overrides: object) -> Any:
        body: dict[str, object] = {
            "customer": self.customer.id,
            "template_order": self.template_order.id,
            "frequency": "weekly",
            "weekday_mask": [],
            "interval_days": None,
            "start_date": (date(2026, 5, 6) + timedelta(days=1)).isoformat(),
        }
        body.update(overrides)
        return (client or self.client).post(
            ENDPOINT,
            data=json.dumps(body),
            content_type="application/json",
            HTTP_HOST=host or self.TENANT_DOMAIN,
        )

    def test_nulklant_maakt_zelf_een_lopende_afspraak_op_rekening(self) -> None:
        response = self._post()

        self.assertEqual(response.status_code, 201, response.content)
        schedule = OrderSchedule.objects.get(pk=response.json()["id"])
        self.assertTrue(schedule.is_active)
        self.assertFalse(schedule.created_by_tenant)
        assert schedule.template is not None
        self.assertEqual(schedule.template.payment_method, "on_account")
        self.assertFalse(DirectDebitMandate.objects.for_tenant(self.tenant).exists())

    def test_nulklant_die_toch_incasso_kiest_krijgt_een_nette_weigering(self) -> None:
        response = self._post(payment_method="direct_debit")

        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn(REASON_NIETS_TE_BETALEN, json.dumps(response.json()))
        self.assertFalse(OrderSchedule.objects.for_tenant(self.tenant).exists())
        self.assertFalse(DirectDebitMandate.objects.for_tenant(self.tenant).exists())

    def test_nulklant_kan_geen_betaalwijze_per_keer_kiezen(self) -> None:
        """Een Mollie-afspraak zou elke week een onbetaalbare bestelling van nul geven."""
        response = self._post(payment_method="mollie")

        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn(REASON_NIETS_TE_BETALEN, json.dumps(response.json()))
        self.assertFalse(OrderSchedule.objects.for_tenant(self.tenant).exists())

    def test_nulklant_mag_op_rekening_expliciet_kiezen(self) -> None:
        response = self._post(payment_method="on_account")
        self.assertEqual(response.status_code, 201, response.content)

    def _met_optie_met_meerprijs(self) -> None:
        """Een regel met een optie van 0,50 die de korting niet raakt."""
        product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("5.00")
        )
        optie = ProductOption.objects.create(
            product=product, name="Gesneden", price_adjustment=Decimal("0.50")
        )
        OrderLine.objects.create(
            order=self.template_order,
            product=product,
            quantity=1,
            unit_price=Decimal("0.00"),
            total_price=Decimal("0.50"),
            total_tax=Decimal("0.04"),
            tax_rate=Decimal("0.0900"),
            selected_options=[{"id": str(optie.pk), "name": "Gesneden", "price": "0.50"}],
        )

    def test_klant_met_net_geen_volle_korting_en_een_bedrag_gaat_via_incasso(self) -> None:
        """Besluit 1a: er valt iets te betalen, dus geen nulpad; incasso gaat gewoon open.

        Bij 100% korting kost afhalen niets meer (gratis is gratis), dus 99%.
        """
        self._met_optie_met_meerprijs()
        self.account.discount_percentage = Decimal("99.00")
        self.account.save(update_fields=["discount_percentage"])

        zonder = self._post()
        self.assertEqual(zonder.status_code, 400, zonder.content)
        self.assertFalse(OrderSchedule.objects.for_tenant(self.tenant).exists())

        met_incasso = self._post(payment_method="direct_debit")
        self.assertEqual(met_incasso.status_code, 201, met_incasso.content)
        self.assertEqual(DirectDebitMandate.objects.for_tenant(self.tenant).count(), 1)

    def test_gewone_klant_zonder_rekening_kan_alleen_via_incasso(self) -> None:
        """Regressie: zonder 100% korting geeft "geen betaalwijze" nog steeds een 400."""
        self.account.discount_percentage = Decimal("20.00")
        self.account.save(update_fields=["discount_percentage"])
        # Een bestelling die iets kost: op nul kan geen incasso (koude blik 4).
        self._met_optie_met_meerprijs()

        zonder = self._post()
        self.assertEqual(zonder.status_code, 400, zonder.content)
        self.assertFalse(OrderSchedule.objects.for_tenant(self.tenant).exists())

        met_incasso = self._post(payment_method="direct_debit")
        self.assertEqual(met_incasso.status_code, 201, met_incasso.content)
        self.assertEqual(DirectDebitMandate.objects.for_tenant(self.tenant).count(), 1)

    def test_nulklant_van_een_andere_bakkerij_telt_hier_niet(self) -> None:
        """Tenant-isolatie: zijn korting bij bakkerij B opent niets bij bakkerij A."""
        ander_user = User.objects.create_user(username="nul-b", password="pw")
        CustomerAccount.objects.create(
            user=ander_user,
            customer=self.other_customer,
            tenant=self.other_tenant,
            allows_on_account=False,
            discount_percentage=Decimal("100.00"),
        )
        ander = Client()
        ander.force_login(ander_user)

        response = self._post(client=ander)

        # De permissie-laag weigert al (403); een 400 zou ook dicht zijn. Nooit een 201.
        self.assertIn(response.status_code, (400, 403), response.content)
        self.assertFalse(OrderSchedule.objects.for_tenant(self.tenant).exists())
