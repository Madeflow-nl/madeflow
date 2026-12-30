"""Beheer van kortingscodes: opslaan per soort, lijstlabel, log en sats-waarschuwing."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from payments.models import TenantPaymentSettings
from products.models import Product
from promotions.models import PromoCode
from promotions.services.admin import (
    SATS_WITHOUT_BITCOIN,
    discount_label,
    promo_overview,
    sats_warning,
    save_promo_code,
)


class _Opzet(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.promo_codes_enabled = True
        self.tenant.save(update_fields=["promo_codes_enabled"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Tarwebloem", variant_name="5 kg", is_active=True
        )

    def data(self, **extra: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            "code": "NODERUNNERS",
            "kind": PromoCode.KIND_SATS,
            "reward_product": None,
            "discount_amount": None,
            "discount_percentage": None,
            "discount_sats": 2100,
            "min_amount_incl": Decimal("0"),
            "starts_on": date(2026, 11, 1),
            "ends_on": date(2026, 12, 31),
            "is_active": True,
        }
        base.update(extra)
        return base

    def _enable_bitcoin(self) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()


class DiscountAdminServiceTests(_Opzet):
    def test_save_per_kind_and_log_kind_and_amount(self) -> None:
        promo = save_promo_code(tenant=self.tenant, actor=self.user, data=self.data())
        self.assertEqual((promo.kind, promo.discount_sats), ("sats", 2100))
        log = ActivityLog.objects.get(tenant=self.tenant, action="promo_code_created")
        self.assertEqual(log.changes["kind"], "sats")
        self.assertEqual(log.changes["discount_sats"], 2100)
        # Wijzigen naar euro: het sats-veld valt weg (formulier leegt, model bewaakt).
        promo = save_promo_code(
            tenant=self.tenant,
            actor=self.user,
            data=self.data(kind="eur", discount_sats=None, discount_amount=Decimal("2.10")),
            promo=promo,
        )
        promo.refresh_from_db()
        self.assertEqual(
            (promo.kind, promo.discount_amount, promo.discount_sats), ("eur", Decimal("2.10"), None)
        )
        log = ActivityLog.objects.get(tenant=self.tenant, action="promo_code_updated")
        self.assertEqual(log.changes["discount_amount"], "2.10")

    def test_list_label_per_kind(self) -> None:
        def code(kind: str, **fields: Any) -> PromoCode:
            return PromoCode(tenant=self.tenant, code="X", kind=kind, **fields)

        self.assertEqual(
            discount_label(code("pct", discount_percentage=Decimal("5.00"))), "5% korting"
        )
        self.assertEqual(
            discount_label(code("pct", discount_percentage=Decimal("2.50"))), "2,5% korting"
        )
        self.assertEqual(
            discount_label(code("eur", discount_amount=Decimal("2.10"))), "€ 2,10 korting"
        )
        self.assertEqual(
            discount_label(code("sats", discount_sats=2100)), "2100 sats korting (bitcoin)"
        )
        self.assertEqual(
            discount_label(code("product", reward_product=self.product)),
            "Gratis: Tarwebloem (5 kg)",
        )
        save_promo_code(tenant=self.tenant, actor=self.user, data=self.data())
        self.assertEqual(
            [row.reward_label for row in promo_overview(self.tenant)],
            ["2100 sats korting (bitcoin)"],
        )

    def test_sats_warning_only_without_bitcoin(self) -> None:
        promo = save_promo_code(tenant=self.tenant, actor=self.user, data=self.data())
        self.assertEqual(sats_warning(self.tenant, promo), SATS_WITHOUT_BITCOIN)
        self._enable_bitcoin()
        self.tenant.refresh_from_db()
        self.assertEqual(sats_warning(self.tenant, promo), "")
        euro = PromoCode(tenant=self.tenant, kind="eur", discount_amount=Decimal("1"))
        self.assertEqual(sats_warning(self.tenant, euro), "")
