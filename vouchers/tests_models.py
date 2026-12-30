"""Cadeaubon met saldo: wat het model zelf afdwingt, los van elke service."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from vouchers.models import GiftVoucher, GiftVoucherMutation

NU = timezone.make_aware(datetime(2026, 12, 5, 12, 0))


def _bon(tenant: Tenant, digest: str = "d1", **kwargs: Any) -> GiftVoucher:
    velden = {
        "tenant": tenant,
        "code": "7K2M-9XQP-4HTD",
        "code_digest": digest,
        "code_tail": "4HTD",
        "initial_amount": Decimal("25.00"),
        "balance": Decimal("25.00"),
    }
    velden.update(kwargs)
    return GiftVoucher.objects.create(**velden)


class GiftVoucherModelTests(MadeFlowTestCase):
    def test_saldo_kan_niet_onder_nul(self) -> None:
        bon = _bon(self.tenant)
        with self.assertRaises(IntegrityError), transaction.atomic():
            GiftVoucher.objects.filter(pk=bon.pk).update(balance=Decimal("-0.01"))

    def test_saldo_kan_niet_boven_de_beginwaarde(self) -> None:
        bon = _bon(self.tenant)
        with self.assertRaises(IntegrityError), transaction.atomic():
            GiftVoucher.objects.filter(pk=bon.pk).update(balance=Decimal("25.01"))

    def test_zelfde_code_twee_keer_bij_een_bakkerij_kan_niet(self) -> None:
        _bon(self.tenant)
        with self.assertRaises((IntegrityError, ValidationError)), transaction.atomic():
            _bon(self.tenant)

    def test_bon_met_saldo_is_bruikbaar(self) -> None:
        self.assertTrue(_bon(self.tenant).is_usable(NU))

    def test_lege_bon_is_niet_bruikbaar(self) -> None:
        self.assertFalse(_bon(self.tenant, balance=Decimal("0.00")).is_usable(NU))

    def test_bon_is_bruikbaar_tot_en_met_de_laatste_dag(self) -> None:
        bon = _bon(self.tenant, valid_until=NU.date())
        self.assertTrue(bon.is_usable(NU))
        self.assertFalse(bon.is_expired(NU))

    def test_bon_is_verlopen_na_de_laatste_dag(self) -> None:
        bon = _bon(self.tenant, valid_until=datetime(2026, 12, 4).date())
        self.assertTrue(bon.is_expired(NU))
        self.assertFalse(bon.is_usable(NU))

    def test_geblokkeerde_bon_is_niet_bruikbaar(self) -> None:
        self.assertFalse(_bon(self.tenant, blocked_at=NU).is_usable(NU))

    def test_tekst_van_de_bon_toont_alleen_de_laatste_vier(self) -> None:
        bon = _bon(self.tenant)
        self.assertIn("4HTD", str(bon))
        self.assertNotIn("7K2M", str(bon))

    def test_mutatie_met_bedrag_nul_kan_niet(self) -> None:
        bon = _bon(self.tenant)
        with self.assertRaises(ValidationError):
            GiftVoucherMutation.objects.create(
                tenant=self.tenant,
                voucher=bon,
                kind=GiftVoucherMutation.Kind.REDEEM,
                amount=Decimal("0.00"),
            )

    def test_geldigheid_korter_dan_twee_jaar_kan_niet(self) -> None:
        self.tenant.gift_voucher_valid_months = 12
        with self.assertRaises(ValidationError):
            self.tenant.full_clean()

    def test_geldigheid_van_twee_jaar_mag(self) -> None:
        self.tenant.gift_voucher_valid_months = 24
        self.tenant.full_clean()

    def test_cadeaubonnen_staan_standaard_uit(self) -> None:
        self.assertFalse(self.tenant.gift_vouchers_enabled)
        self.assertIsNone(self.tenant.gift_voucher_valid_months)


class GiftVoucherIsolationTests(TwoTenantTestCase):
    def test_zelfde_code_mag_bij_een_andere_bakkerij(self) -> None:
        _bon(self.tenant)
        _bon(self.other_tenant)
        self.assertEqual(GiftVoucher.objects.for_tenant(self.tenant).count(), 1)
        self.assertEqual(GiftVoucher.objects.for_tenant(self.other_tenant).count(), 1)

    def test_mutatie_van_een_andere_bakkerij_op_de_bon_kan_niet(self) -> None:
        bon = _bon(self.tenant)
        with self.assertRaises(ValidationError):
            GiftVoucherMutation.objects.create(
                tenant=self.other_tenant,
                voucher=bon,
                kind=GiftVoucherMutation.Kind.SALE,
                amount=Decimal("25.00"),
            )
