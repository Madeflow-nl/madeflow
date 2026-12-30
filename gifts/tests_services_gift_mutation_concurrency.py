"""Spec 27 onder echte PostgreSQL-transacties: gelijktijdig wijzigen van een cadeauorder.

Twee kassa's/schermen tegelijk op dezelfde cadeauorder mogen samen nooit een tweede
gratis broodje of een gewijzigde cadeauregel opleveren. Alleen op PostgreSQL; op
SQLite overgeslagen (geen echte rijlocks of parallelle transacties).
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.db import OperationalError, connection, connections
from django.test import TransactionTestCase
from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin
from customers.models import Customer
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.issuance import issue_signup_gift
from gifts.services.quote import GiftCredential
from gifts.services.redemption import prepare_gift_redemption
from kassa.services.upsell import add_upsell_lines
from orders.models import Order, OrderLine, PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from orders.services.order_edit import OrderEditService
from products.models import PriceCategory, Product, ProductPrice, VatCategory


@skipUnless(connection.vendor == "postgresql", "Echte rijlocks vereisen PostgreSQL")
class GiftOrderMutationConcurrencyTests(FrozenTimeMixin, TransactionTestCase):
    # Bewust schone DB: fixtures moeten gecommit zichtbaar zijn voor andere connecties.
    def setUp(self) -> None:
        super().setUp()
        self.tenant = Tenant.objects.create(name="Race", slug="giftmut", domain="giftmut.test")
        vat = VatCategory.objects.create(
            tenant=self.tenant, slug="laag", name="Laag", rate=Decimal("0.09")
        )
        category = PriceCategory.objects.create(
            tenant=self.tenant, slug="retail", name="Retail", display_incl_vat=True, is_default=True
        )
        self.gift_product = Product.objects.create(
            tenant=self.tenant,
            name="Broodje als cadeautje",
            vat_category=vat,
            is_active=True,
            hide_from_webshop=True,
        )  # zoals op prod: geen prijs
        self.extra = Product.objects.create(
            tenant=self.tenant, name="Krentenbol", vat_category=vat, is_active=True
        )
        ProductPrice.objects.create(product=self.extra, category=category, price=Decimal("1.00"))
        campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=self.gift_product,
            slug="cadeau",
            name="Cadeau",
            is_active=True,
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )
        grant, _ = issue_signup_gift(self.tenant, campaign.pk, "sam@example.com")
        customer = Customer.objects.create(
            tenant=self.tenant, name="anne", email="anne@example.com", price_category=category
        )
        # Geen mailqueue in deze test: alleen de orderregels tellen.
        mail = patch("notifications.email_queue.enqueue.send_email_task")
        mail.start()
        self.addCleanup(mail.stop)
        self.order, _token = create_order(
            customer=customer,
            lines=[OrderLineInput(product_id=self.extra.pk, quantity=2)],
            fulfilment_type="pickup",
            payment_method="cod",
            tenant=self.tenant,
            pickup_date=timezone.localdate() + timedelta(days=3),
            pickup_location=PickupLocation.objects.create(tenant=self.tenant, name="Winkel"),
            skip_capacity_check=True,
            gift=prepare_gift_redemption(self.tenant, GiftCredential(code=grant.code)),
        )
        self.grant = GiftGrant.objects.get(pk=grant.pk)
        self.gift_line_id = self.grant.order_line_id
        self.extra_line_id = self.order.lines.get(product=self.extra).pk

    def _run_together(self, *actions: Callable[[], None]) -> list[str]:
        barrier = Barrier(len(actions))

        def run(action: Callable[[], None]) -> str:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = '3s'")
                barrier.wait(timeout=5)
                action()
                return "ok"
            except ValueError as exc:
                return f"refused: {exc}"
            except OperationalError as exc:
                # Bestaand, niet cadeaugebonden: regelbewerking en upsell pakken
                # order- en regelrij in andere volgorde; PostgreSQL breekt er één af.
                return f"aborted: {exc}"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(actions)) as pool:
            futures = [pool.submit(run, action) for action in actions]
            return [future.result(timeout=15) for future in futures]

    def _order(self) -> Order:
        return Order.objects.get(pk=self.order.pk)

    def _backoffice_edit(self, gift_qty: int, extra_qty: int) -> Callable[[], None]:
        def action() -> None:
            OrderEditService().update_order_lines(
                self._order(),
                [
                    {"line_id": self.gift_line_id, "quantity": gift_qty, "price": Decimal("0")},
                    {"line_id": self.extra_line_id, "quantity": extra_qty, "price": Decimal("1")},
                ],
                force=True,
            )

        return action

    def _upsell(self, product: Product) -> Callable[[], None]:
        def action() -> None:
            add_upsell_lines(
                tenant=self.tenant,
                order_id=self.order.pk,
                lines=[{"product_id": product.pk, "quantity": 1}],
                idempotency_key=uuid4(),
            )

        return action

    def assert_one_free_gift(self) -> None:
        free = OrderLine.objects.filter(order_id=self.order.pk, product=self.gift_product)
        self.assertEqual(free.count(), 1)
        line = free.get()
        self.assertEqual((line.pk, line.quantity, line.total_price), (self.gift_line_id, 1, 0))
        self.assertEqual(GiftGrant.objects.get(pk=self.grant.pk).order_line_id, line.pk)

    def test_backoffice_edit_and_upsell_together_keep_one_free_gift(self) -> None:
        results = self._run_together(self._backoffice_edit(1, 3), self._upsell(self.extra))
        self.assertIn("ok", results)
        self.assertTrue(all(r == "ok" or r.startswith("aborted") for r in results), results)
        # Alleen de cadeau-invariant: het totaal bij gelijktijdige gewone
        # regelwijzigingen is een bestaand, niet-cadeaugebonden gedrag.
        self.assert_one_free_gift()

    def test_simultaneous_attempts_at_second_free_gift_are_all_refused(self) -> None:
        results = self._run_together(
            self._backoffice_edit(2, 2),
            self._upsell(self.gift_product),
            self._upsell(self.gift_product),
        )
        self.assertEqual(len(results), 3)
        self.assertTrue(all(result.startswith("refused") for result in results), results)
        self.assert_one_free_gift()
        self.assertEqual(self._order().total, Decimal("2.18"))
