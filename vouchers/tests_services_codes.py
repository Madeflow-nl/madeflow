"""Boncodes: maken, normaliseren, opzoeken; nooit dezelfde code als een actiecode."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.models import Tenant
from core.sentry_filter import scrub_token_text
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from promotions.forms import CODE_IS_VOUCHER, PromoCodeForm
from promotions.models import PromoCode
from vouchers.models import GiftVoucher
from vouchers.services.codes import (
    CODE_LENGTH,
    display_voucher_code,
    find_voucher,
    is_voucher_code,
    new_voucher_code,
    normalize_voucher_code,
    voucher_digest,
)

CODE = "7K2M-9XQP-4HTD"
NU = timezone.make_aware(datetime(2026, 12, 5, 12, 0))


def _bon(tenant: Tenant, code: str = CODE) -> GiftVoucher:
    return GiftVoucher.objects.create(
        tenant=tenant,
        code=code,
        code_digest=voucher_digest(tenant, code),
        code_tail=code[-4:],
        initial_amount=Decimal("25.00"),
        balance=Decimal("25.00"),
    )


class VoucherCodeTests(MadeFlowTestCase):
    def test_normaliseren_negeert_spaties_streepjes_en_kleine_letters(self) -> None:
        self.assertEqual(normalize_voucher_code(" 7k2m 9xqp-4htd "), "7K2M9XQP4HTD")

    def test_normaliseren_weigert_een_verkeerde_lengte(self) -> None:
        self.assertIsNone(normalize_voucher_code("7K2M-9XQP"))

    def test_normaliseren_weigert_tekens_buiten_het_alfabet(self) -> None:
        self.assertIsNone(normalize_voucher_code("7K2M-9XQP-4HT0"))

    def test_normaliseren_weigert_iets_anders_dan_tekst(self) -> None:
        self.assertIsNone(normalize_voucher_code(None))

    def test_weergave_is_drie_blokken_van_vier(self) -> None:
        self.assertEqual(display_voucher_code("7k2m9xqp4htd"), CODE)

    def test_nieuwe_code_heeft_twaalf_tekens_uit_het_alfabet(self) -> None:
        code = new_voucher_code(self.tenant)
        self.assertEqual(len(normalize_voucher_code(code) or ""), CODE_LENGTH)
        self.assertEqual(display_voucher_code(code), code)

    def test_nieuwe_code_is_nooit_een_bestaande_bon(self) -> None:
        _bon(self.tenant)
        with patch(
            "vouchers.services.codes._random_code", side_effect=["7K2M9XQP4HTD", "R3WN6GJC8VYA"]
        ):
            self.assertEqual(new_voucher_code(self.tenant), "R3WN-6GJC-8VYA")

    def test_nieuwe_code_is_nooit_een_bestaande_actiecode(self) -> None:
        PromoCode.objects.create(
            tenant=self.tenant,
            code="7K2M9XQP4HTD",
            kind=PromoCode.KIND_EUR,
            discount_amount=Decimal("5.00"),
            min_amount_incl=Decimal("0.00"),
            starts_at=NU,
            ends_at=NU + timedelta(days=30),
        )
        with patch(
            "vouchers.services.codes._random_code", side_effect=["7K2M9XQP4HTD", "R3WN6GJC8VYA"]
        ):
            self.assertEqual(new_voucher_code(self.tenant), "R3WN-6GJC-8VYA")

    def test_opzoeken_vindt_de_bon_ongeacht_de_opmaak(self) -> None:
        bon = _bon(self.tenant)
        self.assertEqual(find_voucher(self.tenant, "7k2m 9xqp 4htd"), bon)

    def test_opzoeken_van_een_onbekende_of_kapotte_code_geeft_niets(self) -> None:
        _bon(self.tenant)
        self.assertIsNone(find_voucher(self.tenant, "R3WN-6GJC-8VYA"))
        self.assertIsNone(find_voucher(self.tenant, "geen code"))

    def test_is_boncode_herkent_alleen_een_bestaande_bon(self) -> None:
        _bon(self.tenant)
        self.assertTrue(is_voucher_code(self.tenant, CODE))
        self.assertFalse(is_voucher_code(self.tenant, "R3WN-6GJC-8VYA"))

    def test_actiecode_met_de_code_van_een_bon_wordt_geweigerd(self) -> None:
        _bon(self.tenant)
        form = PromoCodeForm(
            {
                "code": "7K2M9XQP4HTD",
                "kind": PromoCode.KIND_EUR,
                "discount_amount": "5.00",
                "min_amount_incl": "0",
                "starts_on": "2026-12-05",
                "ends_on": "2026-12-31",
            },
            tenant=self.tenant,
        )
        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors["code"], [CODE_IS_VOUCHER])

    def test_boncode_komt_niet_leesbaar_in_een_logregel(self) -> None:
        self.assertNotIn("9XQP", scrub_token_text(f"bon {CODE} ingewisseld"))


class VoucherCodeIsolationTests(TwoTenantTestCase):
    def test_bon_van_een_andere_bakkerij_wordt_niet_gevonden(self) -> None:
        _bon(self.other_tenant)
        self.assertIsNone(find_voucher(self.tenant, CODE))
        self.assertFalse(is_voucher_code(self.tenant, CODE))

    def test_digest_verschilt_per_bakkerij(self) -> None:
        self.assertNotEqual(
            voucher_digest(self.tenant, CODE), voucher_digest(self.other_tenant, CODE)
        )
