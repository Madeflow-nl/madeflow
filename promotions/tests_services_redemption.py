"""Verzilveren in de ordertransactie: regel van € 0 boven de drempel, één keer per adres."""

from __future__ import annotations

from datetime import date, time, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.db import transaction
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from gifts.services.quote import GiftCredential
from gifts.services.redemption import GiftRedemption
from orders.models import Order, OrderCreatedVia, PickupLocation
from orders.services.capacity_error import CapacityError, CapacityProblem
from orders.services.order_create import OrderLineInput, create_order
from orders.tests_order_create_post import ADRES
from pricing.utils import incl_to_excl
from products.models import Product, ProductPrice
from promotions.models import PromoCode, PromoRedemption
from promotions.services.quote import (
    PROMO_MAX_REACHED,
    PROMO_SOLD_OUT,
    PROMO_UNKNOWN,
    PROMO_USED,
)
from promotions.services.redemption import (
    PROMO_NOT_WITH_GIFT,
    PROMO_PICKUP_ONLY,
    PromoError,
    PromoRedemptionInput,
    prepare_promo_redemption,
    promo_capacity_guard,
    promo_capacity_line,
    redeem_promo_into_order,
    require_promo_without_gift,
)


class PromoOpzet(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.promo_codes_enabled = True
        self.tenant.save(update_fields=["promo_codes_enabled"])
        self.reward = self._product("Tarwebloem", "13.25", variant_name="5 kg", weight_grams=5000)
        self.mandje = self._product("Rijsmandje", "25.00", brievenbus_per_pakje=1)
        self.cent = self._product("Snoepje", "0.01", brievenbus_per_pakje=100)
        self.promo = PromoCode.objects.create(
            tenant=self.tenant,
            code="GRAANBROEDERS5",
            reward_product=self.reward,
            min_amount_incl=Decimal("50.00"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=30),
            is_active=True,
        )
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")

    def _product(self, naam: str, incl: str, **velden: Any) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag, **velden
        )
        ProductPrice.objects.create(
            product=product,
            category=self.price_category,
            price=incl_to_excl(Decimal(incl), self.vat_laag.rate),
        )
        return product

    def _prepare(self, email: str = "anne@example.com") -> PromoRedemptionInput:
        prepared = prepare_promo_redemption(self.tenant, " graanbroeders 5 ", email)
        assert prepared is not None
        return prepared

    def _bestel(
        self, lines: list[OrderLineInput], promo: PromoRedemptionInput | None, **extra: Any
    ) -> Order:
        kwargs: dict[str, Any] = {
            "customer": self.customer,
            "lines": lines,
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "tenant": self.tenant,
            "pickup_date": timezone.localdate() + timedelta(days=3),
            "pickup_location": self.location,
            "promo": promo,
        }
        kwargs.update(extra)
        order, _token = create_order(**kwargs)
        return order

    def _twee_mandjes(self, extra_cent: int = 0) -> list[OrderLineInput]:
        lines = [OrderLineInput(product_id=self.mandje.pk, quantity=2)]
        if extra_cent:
            lines.append(OrderLineInput(product_id=self.cent.pk, quantity=extra_cent))
        return lines


class PromoRedemptionTests(PromoOpzet):
    def test_at_threshold_adds_free_line_and_redemption(self) -> None:
        order = self._bestel(self._twee_mandjes(), self._prepare())
        gratis = order.lines.get(product=self.reward)
        self.assertEqual(gratis.quantity, 1)
        self.assertEqual(gratis.total_price, Decimal("0.00"))
        self.assertEqual(gratis.total_tax, Decimal("0.00"))
        self.assertEqual(gratis.tax_rate, self.vat_laag.rate)
        redemption = PromoRedemption.objects.get(order=order)
        self.assertEqual(
            (redemption.order_line_id, redemption.email), (gratis.pk, "anne@example.com")
        )
        self.assertEqual(order.total, Decimal("50.00"))
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="promo_redeemed", target_id=str(self.promo.pk)
            ).exists()
        )

    def test_reward_quantity_writes_one_free_line_with_that_many_pieces(self) -> None:
        PromoCode.objects.filter(pk=self.promo.pk).update(reward_quantity=2)
        prepared = self._prepare()
        self.assertEqual(promo_capacity_line(prepared).quantity, 2)
        order = self._bestel(self._twee_mandjes(), prepared)
        gratis = order.lines.get(product=self.reward)
        self.assertEqual(gratis.quantity, 2)
        self.assertEqual(gratis.total_price, Decimal("0.00"))
        self.assertEqual(gratis.total_tax, Decimal("0.00"))
        self.assertEqual(order.total, Decimal("50.00"))
        self.assertEqual(PromoRedemption.objects.get(order=order).order_line_id, gratis.pk)

    def test_below_threshold_order_goes_through_without_gift(self) -> None:
        lame = self._product("Lame", "24.99")
        lines = [
            OrderLineInput(product_id=self.mandje.pk, quantity=1),
            OrderLineInput(product_id=lame.pk, quantity=1),
        ]
        order = self._bestel(lines, self._prepare())
        self.assertEqual(order.total, Decimal("49.99"))
        self.assertFalse(order.lines.filter(product=self.reward).exists())
        self.assertFalse(PromoRedemption.objects.filter(order=order).exists())

    def test_same_email_second_time_rolls_back_whole_order(self) -> None:
        self._bestel(self._twee_mandjes(), self._prepare())
        with self.assertRaisesMessage(PromoError, PROMO_USED):
            self._prepare(" ANNE@example.com ")
        stale = PromoRedemptionInput(
            self.tenant.pk,
            self.promo.pk,
            self.reward.pk,
            None,
            "GRAANBROEDERS5",
            "anne@example.com",
        )
        before = Order.objects.filter(tenant=self.tenant).count()
        with self.assertRaisesMessage(PromoError, PROMO_USED):
            self._bestel(self._twee_mandjes(), stale)
        self.assertEqual(Order.objects.filter(tenant=self.tenant).count(), before)

    def test_db_constraint_is_the_last_safety_net(self) -> None:
        self._bestel(self._twee_mandjes(), self._prepare())
        stale = PromoRedemptionInput(
            self.tenant.pk,
            self.promo.pk,
            self.reward.pk,
            None,
            "GRAANBROEDERS5",
            "anne@example.com",
        )
        with (
            patch("promotions.services.redemption.promo_already_used", return_value=False),
            self.assertRaisesMessage(PromoError, PROMO_USED),
        ):
            self._bestel(self._twee_mandjes(), stale)
        self.assertEqual(PromoRedemption.objects.filter(promo=self.promo).count(), 1)

    def test_sold_out_reward_gives_state_seven_text(self) -> None:
        Product.objects.filter(pk=self.reward.pk).update(houd_voorraad=True)
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        with self.assertRaisesMessage(PromoError, PROMO_SOLD_OUT):
            self._prepare()
        prepared = PromoRedemptionInput(
            self.tenant.pk, self.promo.pk, self.reward.pk, None, "GRAANBROEDERS5", "a@example.com"
        )
        with self.assertRaisesMessage(PromoError, PROMO_SOLD_OUT):
            self._bestel(self._twee_mandjes(), prepared)
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())

    def test_minimum_order_amount_still_applies(self) -> None:
        self.tenant.minimum_order_amount = Decimal("60.00")
        self.tenant.save(update_fields=["minimum_order_amount"])
        with self.assertRaisesMessage(ValueError, "minimale bestelbedrag"):
            self._bestel(self._twee_mandjes(), self._prepare())
        self.assertFalse(PromoRedemption.objects.exists())

    def test_promo_and_gift_together_are_refused(self) -> None:
        gift = GiftRedemption(self.tenant.pk, 1, self.reward.pk, GiftCredential(code="X"))
        with self.assertRaisesMessage(PromoError, PROMO_NOT_WITH_GIFT):
            self._bestel(self._twee_mandjes(), self._prepare(), gift=gift)

    def test_unknown_code_is_refused_before_ordering(self) -> None:
        self.assertIsNone(prepare_promo_redemption(self.tenant, "  ", "a@example.com"))
        with self.assertRaisesMessage(PromoError, PROMO_UNKNOWN):
            prepare_promo_redemption(self.tenant, "ONBEKEND", "a@example.com")

    def test_code_switched_off_after_prepare_is_refused_at_redeem(self) -> None:
        prepared = self._prepare()
        PromoCode.objects.filter(pk=self.promo.pk).update(is_active=False)
        with self.assertRaisesMessage(PromoError, PROMO_UNKNOWN):
            self._bestel(self._twee_mandjes(), prepared)

    def test_redeem_outside_transaction_is_refused(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant, customer=self.customer, order_date=timezone.now(), total=0
        )
        with (
            patch.object(transaction, "get_connection") as conn,
            self.assertRaises(RuntimeError),
        ):
            conn.return_value.in_atomic_block = False
            redeem_promo_into_order(self._prepare(), order, self.price_category)

    def test_capacity_line_and_helpers(self) -> None:
        prepared = self._prepare()
        line = promo_capacity_line(prepared)
        self.assertEqual((line.product_id, line.quantity), (self.reward.pk, 1))
        require_promo_without_gift(None, has_gift=True)
        require_promo_without_gift(prepared, has_gift=False)

    def test_capacity_guard_only_translates_reward_shortage(self) -> None:
        prepared = self._prepare()

        def problem(product: Product) -> CapacityError:
            return CapacityError(
                [CapacityProblem(product.pk, product.name, 1, 0, date(2026, 5, 9))]
            )

        with self.assertRaisesMessage(PromoError, PROMO_SOLD_OUT), promo_capacity_guard(prepared):
            raise problem(self.reward)
        with self.assertRaises(CapacityError), promo_capacity_guard(prepared):
            raise problem(self.mandje)
        with self.assertRaises(CapacityError), promo_capacity_guard(None):
            raise problem(self.reward)


class PromoPostTests(PromoOpzet):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 1
        self.tenant.production_lead_days = 0
        self.tenant.bezorgdag_kiezen = False
        self.tenant.verzenddagen = [1, 2, 3, 4, 5]
        self.tenant.brievenbuspakje_aan = True
        self.tenant.brievenbus_max_gram = 2000
        self.tenant.save()
        for naam, soort in (("Pakket", "pakket"), ("Brievenbuspakje", "brievenbuspakje")):
            self._product(naam, "6.95", is_shipping_fee=True, shipping_kind=soort, sku=soort)

    def _post(self, promo: PromoRedemptionInput | None) -> Order:
        return self._bestel(
            [OrderLineInput(product_id=self.mandje.pk, quantity=1)],
            promo,
            fulfilment_type="delivery",
            pickup_date=None,
            pickup_location=None,
            shipping_address=ADRES,
            created_via=OrderCreatedVia.WEBSHOP,
        )

    def test_free_bag_turns_letterbox_into_parcel(self) -> None:
        self.promo.min_amount_incl = Decimal("20.00")
        self.promo.save()
        self.assertEqual(self._post(None).shipping_method, "brievenbuspakje")
        order = self._post(self._prepare())
        self.assertTrue(order.lines.filter(product=self.reward).exists())
        self.assertEqual(order.shipping_method, "pakket")
        verzend = order.lines.get(product__is_shipping_fee=True)
        assert verzend.product is not None
        self.assertEqual(verzend.product.shipping_kind, "pakket")

    def test_below_threshold_bag_does_not_make_it_a_parcel(self) -> None:
        # Mandje 25,00 onder de drempel van 50: de zak telt niet mee als gewicht.
        order = self._post(self._prepare())
        self.assertEqual(order.shipping_method, "brievenbuspakje")


class PromoPostRegelTests(PromoPostTests):
    """Ook per post (besluit checkplan 2b): aan = alleen de verzending betalen, uit = geweigerd."""

    def _alleen_cadeau_per_post(self) -> Order:
        return self._bestel(
            [],
            self._prepare(),
            fulfilment_type="delivery",
            pickup_date=None,
            pickup_location=None,
            shipping_address=ADRES,
            created_via=OrderCreatedVia.WEBSHOP,
        )

    def test_only_gift_by_post_costs_only_the_shipping(self) -> None:
        PromoCode.objects.filter(pk=self.promo.pk).update(min_amount_incl=Decimal("0"))
        order = self._alleen_cadeau_per_post()
        self.assertTrue(order.lines.filter(product=self.reward, total_price=0).exists())
        self.assertEqual(order.total, Decimal("6.95"))
        self.assertEqual(order.shipping_method, "pakket")

    def test_post_without_allows_post_is_refused_in_the_safety_net(self) -> None:
        PromoCode.objects.filter(pk=self.promo.pk).update(
            min_amount_incl=Decimal("0"), allows_post=False
        )
        with self.assertRaisesMessage(PromoError, PROMO_PICKUP_ONLY):
            self._alleen_cadeau_per_post()
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())


class PromoAlleenCadeauTests(PromoOpzet):
    def test_threshold_raised_after_prepare_gives_no_empty_order(self) -> None:
        # Koude blik 15 okt (7): de drempel gaat omhoog tussen voorcontrole en bestellen.
        PromoCode.objects.filter(pk=self.promo.pk).update(min_amount_incl=Decimal("0"))
        prepared = self._prepare()
        PromoCode.objects.filter(pk=self.promo.pk).update(min_amount_incl=Decimal("5"))
        with self.assertRaises(ValueError):  # vóór de transactie: lege mand
            self._bestel([], prepared)
        # De race: de voorcontrole zag nog € 0, de lock ziet € 5.
        with (
            patch("promotions.services.redemption.promo_for_order", return_value=prepared),
            self.assertRaisesMessage(PromoError, "Voeg minstens één product toe."),
        ):
            self._bestel([], prepared)
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())


class PromoMaximumTests(PromoOpzet):
    """Maximaal aantal keer (besluit checkplan 1a): vrijgegeven plekken tellen niet."""

    def setUp(self) -> None:
        super().setUp()
        PromoCode.objects.filter(pk=self.promo.pk).update(max_uses=2)

    def _ok(self, email: str) -> Order:
        return self._bestel(self._twee_mandjes(), self._prepare(email))

    def test_third_order_is_refused_and_cancel_frees_a_place(self) -> None:
        from orders.services.order_status import OrderStatusService

        first = self._ok("a@example.com")
        self._ok("b@example.com")
        with self.assertRaisesMessage(PromoError, PROMO_MAX_REACHED):
            self._prepare("c@example.com")
        OrderStatusService().transition(first, "cancelled", reason="test", via="system")
        self._ok("c@example.com")
        self.assertEqual(
            PromoRedemption.objects.filter(promo=self.promo, released_at__isnull=True).count(), 2
        )

    def test_maximum_is_checked_again_under_the_lock(self) -> None:
        late = self._prepare("c@example.com")  # vooraf nog vrij
        self._ok("a@example.com")
        self._ok("b@example.com")
        before = Order.objects.count()
        with self.assertRaisesMessage(PromoError, PROMO_MAX_REACHED):
            self._bestel(self._twee_mandjes(), late)
        self.assertEqual(Order.objects.count(), before)


class PromoTenantTests(FrozenTimeMixin, TwoTenantTestCase):
    def test_code_of_other_tenant_is_unknown_and_input_is_bound(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="Meel", vat_category=self.vat_laag
        )
        promo = PromoCode.objects.create(
            tenant=self.tenant,
            code="GRAANBROEDERS5",
            reward_product=product,
            min_amount_incl=Decimal("0.00"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=1),
            is_active=True,
        )
        self.other_tenant.promo_codes_enabled = True
        self.other_tenant.save(update_fields=["promo_codes_enabled"])
        with self.assertRaisesMessage(PromoError, PROMO_UNKNOWN):
            prepare_promo_redemption(self.other_tenant, "GRAANBROEDERS5", "a@example.com")
        order = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            order_date=timezone.now(),
            total=0,
        )
        foreign = PromoRedemptionInput(
            self.tenant.pk, promo.pk, product.pk, None, promo.code, "a@example.com"
        )
        with transaction.atomic(), self.assertRaisesMessage(PromoError, PROMO_UNKNOWN):
            redeem_promo_into_order(foreign, order, self.other_price_category)
