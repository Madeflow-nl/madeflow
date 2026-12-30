"""Tests: een offline kassaverkoop telt op de dag van afrekenen (genereer_nakomers)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch
from uuid import uuid4

from django.core.management import call_command
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from kassa.services.checkout import checkout_counter_sale
from orders.models import DailyRevenue, Order
from orders.services.daily_revenue import generate_daily_revenue, genereer_nakomers
from payments.models import Payment
from products.models import Product, ProductPrice

_RECEIPT_PATH = "kassa.services.checkout.enqueue_receipt"


class OfflineVerkoopTeltOpDagVanAfrekenenTests(MadeFlowTestCase):
    """Dagomzet, rapportage en kassatelling: het moment van afrekenen, niet van doorkomen."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.offline_kassa_enabled = True
        self.tenant.save(update_fields=["offline_kassa_enabled"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )
        self.moment = timezone.now() - timedelta(days=2)
        self.dag = timezone.localtime(self.moment).date()

    def _offline(self, method: str = "contant") -> Order:
        with patch(_RECEIPT_PATH, return_value=True):
            return checkout_counter_sale(
                tenant=self.tenant,
                lines=[{"product_id": self.product.pk, "quantity": 1, "selected_option_ids": []}],
                method=method,
                idempotency_key=uuid4(),
                offline_afgerekend_op=self.moment,
            ).order

    def test_tijdstippen_zijn_het_moment_van_afrekenen(self) -> None:
        order = self._offline()
        order.refresh_from_db()
        self.assertEqual(order.completed_at, self.moment)
        self.assertEqual(order.order_date, self.moment)
        self.assertEqual(Payment.objects.get(order=order).paid_at, self.moment)

    def test_nakomer_op_niet_gepushte_dag_wordt_samengevoegd(self) -> None:
        eerste = self._offline()
        generate_daily_revenue(self.tenant, self.dag)
        dagomzet = DailyRevenue.objects.get(tenant=self.tenant, date=self.dag)
        nakomer = self._offline("pin")
        genereer_nakomers(self.tenant, timezone.localdate() - timedelta(days=1))
        nakomer.refresh_from_db()
        eerste.refresh_from_db()
        self.assertEqual(nakomer.daily_revenue_id, dagomzet.pk)
        self.assertEqual(eerste.daily_revenue_id, dagomzet.pk)
        self.assertEqual(DailyRevenue.objects.filter(tenant=self.tenant).count(), 1)

    def test_nakomer_op_geboekte_dag_krijgt_plus_correctie_op_die_dag(self) -> None:
        self._offline()
        generate_daily_revenue(self.tenant, self.dag)
        DailyRevenue.objects.filter(tenant=self.tenant).update(accounting_sync_status="synced")
        nakomer = self._offline()
        genereer_nakomers(self.tenant, timezone.localdate() - timedelta(days=1))
        nakomer.refresh_from_db()
        correctie = DailyRevenue.objects.get(tenant=self.tenant, is_correction=True)
        self.assertEqual(correctie.date, self.dag)
        self.assertEqual(nakomer.daily_revenue_id, correctie.pk)
        self.assertGreater(correctie.total_incl_vat, 0)

    def test_nachtrun_pakt_nakomer_op_ook_als_hij_up_to_date_is(self) -> None:
        self._offline()
        generate_daily_revenue(self.tenant, self.dag)
        DailyRevenue.objects.create(
            tenant=self.tenant, date=timezone.localdate() - timedelta(days=1)
        )  # nieuwste dag al gegenereerd: geen nieuwe dagen
        nakomer = self._offline()
        call_command("generate_daily_revenue", tenant=self.tenant.slug, stdout=StringIO())
        nakomer.refresh_from_db()
        dagomzet = nakomer.daily_revenue
        assert dagomzet is not None
        self.assertEqual(dagomzet.date, self.dag)

    def test_nakomers_boekt_niets_dubbel(self) -> None:
        self._offline()
        gisteren = timezone.localdate() - timedelta(days=1)
        genereer_nakomers(self.tenant, gisteren)
        genereer_nakomers(self.tenant, gisteren)
        self.assertEqual(DailyRevenue.objects.filter(tenant=self.tenant).count(), 1)
