"""Een actiecode is uniek per bakkerij, wijst naar een eigen product en wordt één keer per adres verzilverd."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, OrderLine
from products.models import Product
from promotions.codes import normalize_promo_code
from promotions.models import PromoCode, PromoRedemption


class PromoCodeModelTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(tenant=self.tenant, name="Tarwebloem 5 kg")

    def promo(self, code: str = "GRAANBROEDERS5", **overrides: object) -> PromoCode:
        fields: dict[str, object] = {
            "tenant": self.tenant,
            "code": code,
            "reward_product": self.product,
            "min_amount_incl": Decimal("50.00"),
            "starts_at": timezone.now(),
            "ends_at": timezone.now() + timedelta(days=30),
        }
        fields.update(overrides)
        return PromoCode(**fields)

    def test_flag_is_off_by_default(self) -> None:
        tenant = Tenant.objects.create(name="Nieuwe Bakkerij", slug="nieuw")
        self.assertFalse(tenant.promo_codes_enabled)

    def test_new_code_is_inactive_by_default(self) -> None:
        promo = self.promo()
        promo.save()
        self.assertFalse(promo.is_active)

    def test_defaults_keep_existing_codes_as_they_were(self) -> None:
        # Na de migratie: onbeperkt en ook per post, zoals WELKOMHOEKJE nu werkt.
        promo = self.promo()
        promo.save()
        promo.refresh_from_db()
        self.assertEqual((promo.max_uses, promo.allows_post), (None, True))

    def test_max_uses_zero_is_refused_by_the_database_too(self) -> None:
        promo = self.promo()
        promo.save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            PromoCode.objects.filter(pk=promo.pk).update(max_uses=0)

    def test_reward_quantity_defaults_to_one_and_stays_in_range(self) -> None:
        promo = self.promo()
        promo.save()
        promo.refresh_from_db()
        self.assertEqual(promo.reward_quantity, 1)
        for fout in (0, 13):
            with self.assertRaises(IntegrityError), transaction.atomic():
                PromoCode.objects.filter(pk=promo.pk).update(reward_quantity=fout)

    def test_reward_quantity_belongs_to_a_gift_code_only(self) -> None:
        promo = self.promo(
            "KORTING5",
            kind=PromoCode.KIND_EUR,
            reward_product=None,
            discount_amount=Decimal("5.00"),
            reward_quantity=2,
        )
        with self.assertRaises(ValidationError) as ctx:
            promo.full_clean()
        self.assertIn("reward_quantity", ctx.exception.message_dict)

    def test_code_is_normalized_on_save(self) -> None:
        promo = self.promo(" graan-broeders 5 ")
        promo.save()
        self.assertEqual(promo.code, "GRAANBROEDERS5")

    def test_code_with_punctuation_or_too_short_is_rejected(self) -> None:
        for raw in ("GRAAN!5", "AB", "X" * 33):
            with self.subTest(raw=raw), self.assertRaises(ValidationError) as ctx:
                self.promo(raw).save()
            self.assertIn("code", ctx.exception.message_dict)

    def test_code_is_unique_per_tenant(self) -> None:
        self.promo().save()
        with self.assertRaises(ValidationError):
            self.promo("graanbroeders5").save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            PromoCode.objects.bulk_create([self.promo()])

    def test_same_code_at_another_tenant_is_allowed(self) -> None:
        self.promo().save()
        other_product = Product.objects.create(tenant=self.other_tenant, name="Ander meel")
        other = self.promo(tenant=self.other_tenant, reward_product=other_product)
        other.save()
        self.assertEqual(PromoCode.objects.for_tenant(self.other_tenant).count(), 1)

    def test_reward_product_of_other_tenant_is_rejected(self) -> None:
        other_product = Product.objects.create(tenant=self.other_tenant, name="Ander meel")
        with self.assertRaises(ValidationError) as ctx:
            self.promo(reward_product=other_product).save()
        self.assertIn("reward_product", ctx.exception.message_dict)

    def test_end_must_be_after_start(self) -> None:
        now = timezone.now()
        with self.assertRaises(ValidationError) as ctx:
            self.promo(starts_at=now, ends_at=now).save()
        self.assertIn("ends_at", ctx.exception.message_dict)

    def test_negative_minimum_is_rejected(self) -> None:
        with self.assertRaises(ValidationError) as ctx:
            self.promo(min_amount_incl=Decimal("-0.01")).save()
        self.assertIn("min_amount_incl", ctx.exception.message_dict)

    def test_normalize_matches_saved_form(self) -> None:
        self.assertEqual(normalize_promo_code(" graanbroeders-5 "), "GRAANBROEDERS5")
        self.assertEqual(normalize_promo_code(""), "")


class PromoRedemptionModelTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(tenant=self.tenant, name="Tarwebloem 5 kg")
        self.promo = PromoCode.objects.create(
            tenant=self.tenant,
            code="GRAANBROEDERS5",
            reward_product=self.product,
            min_amount_incl=Decimal("50.00"),
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=30),
        )

    def order_with_line(self, tenant: Tenant | None = None) -> tuple[Order, OrderLine]:
        tenant = tenant or self.tenant
        customer = self.customer if tenant == self.tenant else self.other_customer
        order = Order.objects.create(
            tenant=tenant, customer=customer, order_date=timezone.now(), total=0
        )
        line = OrderLine.objects.create(
            order=order, product=self.product, quantity=1, unit_price=0, total_price=0
        )
        return order, line

    def redemption(self, email: str = "anne@example.com") -> PromoRedemption:
        order, line = self.order_with_line()
        return PromoRedemption(
            tenant=self.tenant, promo=self.promo, order=order, order_line=line, email=email
        )

    def test_email_is_normalized_and_unique_per_promo(self) -> None:
        first = self.redemption(" Anne@Example.COM ")
        first.save()
        self.assertEqual(first.email, "anne@example.com")
        with self.assertRaises(ValidationError):
            self.redemption().save()
        second = self.redemption("noor@example.com")
        second.save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            PromoRedemption.objects.filter(tenant=self.tenant, pk=second.pk).update(
                email="ANNE@example.com"
            )

    def test_order_of_other_tenant_is_rejected(self) -> None:
        redemption = self.redemption()
        other_order = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            order_date=timezone.now(),
            total=0,
        )
        redemption.order = other_order
        with self.assertRaises(ValidationError) as ctx:
            redemption.save()
        self.assertIn("order", ctx.exception.message_dict)

    def test_line_must_belong_to_the_order(self) -> None:
        redemption = self.redemption()
        _, other_line = self.order_with_line()
        redemption.order_line = other_line
        with self.assertRaises(ValidationError) as ctx:
            redemption.save()
        self.assertIn("order_line", ctx.exception.message_dict)
