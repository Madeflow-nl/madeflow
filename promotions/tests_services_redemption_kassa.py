"""Verzilveren aan de kassa-balie zonder e-mailadres: dan telt alleen het maximum (PLAN_KASSA_ACTIECODES)."""

from __future__ import annotations

from decimal import Decimal

from promotions.models import PromoCode, PromoRedemption
from promotions.services.quote import PROMO_MAX_REACHED, PROMO_USED
from promotions.services.redemption import PromoError, prepare_promo_redemption
from promotions.tests_services_redemption_discount import DiscountOpzet


class KassaZonderEmailTests(DiscountOpzet):
    def _balie(self, code: str, email: str = "") -> Decimal:
        prepared = prepare_promo_redemption(
            self.tenant, code, email, payment_method="cod", email_optional=True
        )
        assert prepared is not None
        order = self._bestel(prepared, method="cod")
        return Decimal("37.40") - order.total

    def test_without_email_only_max_uses_counts(self) -> None:
        self._code(PromoCode.KIND_EUR, "KASSATEST", discount_amount=Decimal("2.00"), max_uses=2)
        self.assertEqual(self._balie("KASSATEST"), Decimal("2.00"))
        self.assertEqual(self._balie("KASSATEST"), Decimal("2.00"))
        with self.assertRaisesMessage(PromoError, PROMO_MAX_REACHED):
            self._balie("KASSATEST")
        self.assertEqual(
            list(
                PromoRedemption.objects.filter(promo__code="KASSATEST").values_list(
                    "email", flat=True
                )
            ),
            ["", ""],
        )

    def test_voucher_with_max_one_is_used_up_without_email(self) -> None:
        self._code(PromoCode.KIND_EUR, "TESTBON1", discount_amount=Decimal("12.50"), max_uses=1)
        self.assertEqual(self._balie("TESTBON1"), Decimal("12.50"))
        with self.assertRaisesMessage(PromoError, PROMO_MAX_REACHED):
            self._balie("TESTBON1")

    def test_with_email_once_per_address_still_holds(self) -> None:
        self._code(PromoCode.KIND_PCT, "KASSATEST", discount_percentage=Decimal("10"))
        self._balie("KASSATEST", "Anne@Example.com ")
        with self.assertRaisesMessage(PromoError, PROMO_USED):
            self._balie("KASSATEST", "anne@example.com")
        self.assertEqual(self._balie("KASSATEST"), Decimal("3.74"))

    def test_empty_email_outside_the_counter_is_refused(self) -> None:
        self._code(PromoCode.KIND_EUR, "KASSATEST", discount_amount=Decimal("2.00"))
        with self.assertRaises(ValueError):
            prepare_promo_redemption(self.tenant, "KASSATEST", " ", payment_method="mollie")

    def test_code_of_another_tenant_is_unknown_at_the_counter(self) -> None:
        from core.models import Tenant
        from promotions.services.quote import PROMO_UNKNOWN

        ander = Tenant.objects.create(name="Andere bakker", slug="andere-bakker")
        self._code(PromoCode.KIND_EUR, "KASSATEST", discount_amount=Decimal("2.00"))
        with self.assertRaisesMessage(PromoError, PROMO_UNKNOWN):
            prepare_promo_redemption(ander, "KASSATEST", "", email_optional=True)
