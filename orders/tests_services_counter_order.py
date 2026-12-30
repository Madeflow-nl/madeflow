"""Directe tests voor de methode-onafhankelijke kern van een toonbankbetaling.

`orders/services/counter_order.py` draagt het geldpad van de kassa: de
idempotentie-poort, het aanmaken van de onbetaalde counter-order, en de
afronding van een EUR 0-order. De betaalspecifieke starters (Mollie-QR, bitcoin)
bouwen daar allemaal op.

Waarom deze module bestaat terwijl de order-create-tests er al langs komen: die
gaan door de view of de API en raken deze functies indirect. Het waarheids-
contract dat hier getest wordt ("nooit op betaald zetten, dat doet uitsluitend de
webhook", "het bedrag-plafond is geen achterdeur") kun je breken zonder dat een
view-test het merkt. De service-test-coverage-gate vroeg hier terecht om.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from django.db import IntegrityError, transaction

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, OrderCreatedVia
from orders.services.counter_order import (
    create_counter_order,
    finalize_zero_amount_counter_order,
    find_existing_counter_order,
)
from orders.services.order_status import InvalidTransitionError
from products.models import Product, ProductPrice


class CounterOrderTestBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )

    def _lines(self, qty: int = 2) -> list[dict[str, object]]:
        return [{"product_id": self.product.pk, "quantity": qty}]

    def _create(self, **overrides: object) -> Order:
        kwargs: dict[str, object] = {
            "tenant": self.tenant,
            "lines": self._lines(),
            "idempotency_key": uuid4(),
            "payment_method": "kassa_qr",
        }
        kwargs.update(overrides)
        return create_counter_order(**kwargs)  # type: ignore[arg-type]


class FindExistingCounterOrderTests(CounterOrderTestBase):
    def test_returns_the_order_started_with_the_same_key(self) -> None:
        key = uuid4()
        order = self._create(idempotency_key=key)

        self.assertEqual(
            find_existing_counter_order(tenant=self.tenant, idempotency_key=key), order
        )

    def test_returns_none_for_an_unknown_key(self) -> None:
        self._create()

        self.assertIsNone(find_existing_counter_order(tenant=self.tenant, idempotency_key=uuid4()))

    def test_the_kassa_pattern_find_then_create_yields_one_order(self) -> None:
        """De poort zoals de starters hem gebruiken: eerst zoeken, dan pas maken."""
        key = uuid4()

        self.assertIsNone(find_existing_counter_order(tenant=self.tenant, idempotency_key=key))
        first = self._create(idempotency_key=key)
        # Tweede klik: de starter vindt de bestaande order en maakt er geen nieuwe.
        found = find_existing_counter_order(tenant=self.tenant, idempotency_key=key)

        self.assertEqual(found, first)
        self.assertEqual(Order.objects.filter(idempotency_key=key).count(), 1)

    def test_creating_twice_with_the_same_key_hits_the_database_grendel(self) -> None:
        """Het vangnet onder de poort: de unique constraint, niet de code.

        Slaat een starter de find-stap over (of racen twee kliks langs elkaar),
        dan is `unique_idempotency_key_per_tenant` wat een tweede order tegenhoudt.
        Zonder deze test bewijst niets dat die grendel er nog is.
        """
        key = uuid4()
        self._create(idempotency_key=key)

        with self.assertRaises(IntegrityError), transaction.atomic():
            self._create(idempotency_key=key)


class CreateCounterOrderTests(CounterOrderTestBase):
    def test_creates_an_unpaid_counter_order(self) -> None:
        order = self._create()

        self.assertEqual(order.fulfilment_type, "counter")
        self.assertEqual(order.created_via, OrderCreatedVia.KASSA)
        # Nooit betaald of afgerond: dat doet uitsluitend de webhook van de
        # gekozen betaaldienst. Zie het waarheids-contract in de module.
        self.assertNotEqual(order.status, "completed")
        self.assertFalse(order.is_paid)

    def test_uses_the_system_counter_customer(self) -> None:
        order = self._create()

        self.assertTrue(order.customer.is_system)
        self.assertEqual(order.customer.tenant, self.tenant)

    def test_receipt_email_is_stored_only_when_given(self) -> None:
        with_mail = self._create(receipt_email="klant@example.com")
        without = self._create()

        self.assertEqual(with_mail.receipt_email, "klant@example.com")
        self.assertEqual(without.receipt_email, "")

    def test_line_totals_come_from_the_product_price(self) -> None:
        order = self._create(lines=self._lines(qty=3))

        # 3 x 3.00 excl. + 9 procent btw. De prijs komt server-side uit
        # ProductPrice, nooit uit de payload.
        self.assertEqual(order.total, Decimal("9.81"))

    def test_a_free_amount_above_the_cap_is_refused(self) -> None:
        """Het plafond is kanaal-kennis en mag geen achterdeur zijn."""
        lines = [
            {
                "free_amount": Decimal("50.00"),
                "quantity": 1,
                "vat_category_id": self.vat_laag.pk,
            }
        ]

        with self.assertRaises(ValueError) as ctx:
            self._create(lines=lines, free_amount_cap=Decimal("25.00"))

        # Expliciet op de boodschap: anders slaagt deze test ook op een heel
        # andere ValueError (bijvoorbeeld een ontbrekende btw-categorie) en
        # bewijst hij niets over het plafond.
        self.assertIn("maximum", str(ctx.exception))
        self.assertFalse(Order.objects.filter(fulfilment_type="counter").exists())

    def test_a_free_amount_within_the_cap_is_accepted(self) -> None:
        lines = [
            {
                "free_amount": Decimal("10.00"),
                "quantity": 1,
                "vat_category_id": self.vat_laag.pk,
            }
        ]

        order = self._create(lines=lines, free_amount_cap=Decimal("25.00"))

        # Toonbank is B2C: het ingetikte bedrag is inclusief btw.
        self.assertEqual(order.total, Decimal("10.00"))

    def test_without_a_cap_a_free_amount_is_unlimited(self) -> None:
        """Legt het default-gedrag vast: `free_amount_cap=None` is GEEN plafond.

        Alle huidige starters geven een cap mee. Een nieuwe starter die het
        argument vergeet krijgt stil geen plafond; deze test maakt dat zichtbaar
        als iemand de default ooit wil veranderen.
        """
        lines = [
            {
                "free_amount": Decimal("9999.00"),
                "quantity": 1,
                "vat_category_id": self.vat_laag.pk,
            }
        ]

        order = self._create(lines=lines)

        self.assertEqual(order.total, Decimal("9999.00"))

    def test_empty_lines_are_refused(self) -> None:
        with self.assertRaises(ValueError):
            self._create(lines=[])


class FinalizeZeroAmountCounterOrderTests(CounterOrderTestBase):
    """Draait de echte afronding, niet twee mocks.

    Met beide medewerkers gemockt bewees de test alleen dat er twee namen worden
    aangeroepen, en zou hij ook groen zijn op een order van EUR 6,54 die in
    werkelijkheid `InvalidTransitionError` gooit (de transitie-guard laat alleen
    `total <= 0` door). Daarom hier een echte EUR 0-order.
    """

    def setUp(self) -> None:
        super().setUp()
        self.gratis = Product.objects.create(
            tenant=self.tenant, name="Proefje", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.gratis, category=self.price_category, price=Decimal("0.00")
        )

    def _zero_order(self) -> Order:
        order = self._create(lines=[{"product_id": self.gratis.pk, "quantity": 1}])
        self.assertEqual(order.total, Decimal("0.00"))  # anders test dit niets
        return order

    def test_a_zero_amount_order_is_finalized_without_a_payment_provider(self) -> None:
        order = self._zero_order()
        self.assertEqual(order.status, "pending")

        finalize_zero_amount_counter_order(order)

        order.refresh_from_db()
        # Geen betaaldienst, dus geen webhook die dit anders zou doen.
        self.assertEqual(order.status, "completed")

    def test_running_it_twice_changes_nothing(self) -> None:
        order = self._zero_order()

        finalize_zero_amount_counter_order(order)
        finalize_zero_amount_counter_order(order)

        order.refresh_from_db()
        self.assertEqual(order.status, "completed")

    def test_a_paid_order_is_refused_instead_of_silently_finalized(self) -> None:
        """Fail-closed: een EUR > 0-order zonder betaling mag hier niet doorheen."""
        order = self._create()  # EUR 6,54
        self.assertGreater(order.total, Decimal("0.00"))

        with self.assertRaises(InvalidTransitionError):
            finalize_zero_amount_counter_order(order)

        order.refresh_from_db()
        self.assertEqual(order.status, "pending")


class CounterOrderTenantIsolationTests(TwoTenantTestCase):
    def test_a_key_from_another_tenant_is_never_found(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("3.00")
        )
        key = uuid4()
        create_counter_order(
            tenant=self.tenant,
            lines=[{"product_id": product.pk, "quantity": 1}],
            idempotency_key=key,
            payment_method="kassa_qr",
        )

        self.assertIsNotNone(find_existing_counter_order(tenant=self.tenant, idempotency_key=key))
        self.assertIsNone(
            find_existing_counter_order(tenant=self.other_tenant, idempotency_key=key)
        )
