"""Een afgeronde bak van de ovenwekker vastleggen en optellen (ADR-0017)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from core.test_base import LokaleApparatenAanMixin, TwoTenantTestCase
from production.models import GemeldeBak
from production.services.gemelde_bak import (
    MAX_AANTAL,
    bakdatum_van,
    gebakken_per_product,
    meld_bak,
)
from production.services.oven_screen_device import issue_oven_screen_credential
from products.models import Product

AMS = ZoneInfo("Europe/Amsterdam")
NU = datetime(2026, 11, 7, 6, 30, tzinfo=AMS)
ZATERDAG = date(2026, 11, 7)


class GemeldeBakTests(LokaleApparatenAanMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(name="Proefbrood", tenant=self.tenant)
        self.rogge = Product.objects.create(name="Proefrogge", tenant=self.tenant)
        self.vreemd = Product.objects.create(name="Vreemd", tenant=self.other_tenant)

    def _meld(self, **kw: object) -> tuple[GemeldeBak, bool]:
        velden: dict[str, object] = {
            "product_id": self.brood.pk,
            "aantal": 18,
            "afgerond_op": NU - timedelta(minutes=10),
            "bak_id": "bak-0001-abcdef",
            "nu": NU,
        }
        velden.update(kw)
        return meld_bak(self.tenant, **velden)  # type: ignore[arg-type]

    def test_melding_wordt_vastgelegd_op_de_lokale_bakdatum(self) -> None:
        bak, nieuw = self._meld()
        self.assertTrue(nieuw)
        self.assertEqual(
            (bak.tenant, bak.product, bak.aantal, bak.bakdatum),
            (self.tenant, self.brood, 18, ZATERDAG),
        )

    def test_bak_net_na_middernacht_utc_valt_op_de_lokale_dag(self) -> None:
        laat = datetime(2026, 11, 6, 23, 30, tzinfo=ZoneInfo("UTC"))  # 00:30 lokale tijd
        bak, _ = self._meld(afgerond_op=laat)
        self.assertEqual(bak.bakdatum, ZATERDAG)

    def test_bak_vanaf_zes_uur_s_avonds_hoort_bij_morgen(self) -> None:
        vrijdagavond = datetime(2026, 11, 6, 22, 15, tzinfo=AMS)
        bak, _ = self._meld(afgerond_op=vrijdagavond)
        self.assertEqual(bak.bakdatum, ZATERDAG)
        self.assertEqual(bakdatum_van(datetime(2026, 11, 6, 17, 59, tzinfo=AMS)), date(2026, 11, 6))
        self.assertEqual(bakdatum_van(datetime(2026, 11, 6, 18, 0, tzinfo=AMS)), ZATERDAG)
        self.assertEqual(bakdatum_van(datetime(2026, 11, 7, 3, 0, tzinfo=AMS)), ZATERDAG)

    def test_dezelfde_bak_telt_een_keer_ook_met_andere_inhoud(self) -> None:
        eerste, _ = self._meld()
        tweede, nieuw = self._meld(aantal=99, product_id=self.rogge.pk)
        self.assertFalse(nieuw)
        self.assertEqual(tweede.pk, eerste.pk)
        self.assertEqual(gebakken_per_product(self.tenant, ZATERDAG), {self.brood.pk: 18})

    def test_meerdere_bakken_tellen_op_per_product(self) -> None:
        self._meld()
        self._meld(bak_id="bak-0002-abcdef")
        self._meld(bak_id="bak-0003-abcdef", product_id=self.rogge.pk, aantal=5)
        self.assertEqual(
            gebakken_per_product(self.tenant, ZATERDAG), {self.brood.pk: 36, self.rogge.pk: 5}
        )
        self.assertEqual(gebakken_per_product(self.tenant, date(2026, 11, 8)), {})

    def test_product_van_andere_tenant_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            self._meld(product_id=self.vreemd.pk)
        self.assertFalse(GemeldeBak.objects.exists())

    def test_zelfde_bak_id_bij_andere_tenant_is_een_eigen_bak(self) -> None:
        self._meld()
        bak, nieuw = meld_bak(
            self.other_tenant,
            product_id=self.vreemd.pk,
            aantal=4,
            afgerond_op=NU,
            bak_id="bak-0001-abcdef",
            nu=NU,
        )
        self.assertTrue(nieuw)
        self.assertEqual(gebakken_per_product(self.other_tenant, ZATERDAG), {self.vreemd.pk: 4})
        self.assertEqual(gebakken_per_product(self.tenant, ZATERDAG), {self.brood.pk: 18})

    def test_ongeldig_aantal_wordt_geweigerd(self) -> None:
        for aantal in (0, -1, MAX_AANTAL + 1, True, "5"):
            with self.subTest(aantal=aantal), self.assertRaises(ValidationError):
                self._meld(aantal=aantal)

    def test_tijdstip_buiten_het_venster_wordt_geweigerd(self) -> None:
        for moment in (NU + timedelta(minutes=6), NU - timedelta(days=2, minutes=1)):
            with self.subTest(moment=moment), self.assertRaises(ValidationError):
                self._meld(afgerond_op=moment)
        with self.assertRaises(ValidationError):
            self._meld(afgerond_op=datetime(2026, 11, 7, 6, 0))  # zonder tijdzone
        self._meld(afgerond_op=NU + timedelta(minutes=4), bak_id="bak-klok-voor-1")
        self._meld(afgerond_op=NU - timedelta(days=1, hours=23), bak_id="bak-klok-oud-1")

    def test_ongeldig_bak_id_wordt_geweigerd(self) -> None:
        for bak_id in ("", "kort", "met spatie erin", "x" * 65, "bak/0001/abc", None):
            with self.subTest(bak_id=bak_id), self.assertRaises(ValidationError):
                self._meld(bak_id=bak_id)

    def test_device_wordt_bewaard(self) -> None:
        uitgifte = issue_oven_screen_credential(tenant=self.tenant, label="Oven", actor=self.user)
        bak, _ = self._meld(device_id=uitgifte.device.pk)
        self.assertEqual(bak.device_id, uitgifte.device.pk)

    def test_database_weigert_dubbel_bak_id_en_nul(self) -> None:
        self._meld()
        with self.assertRaises(IntegrityError), transaction.atomic():
            GemeldeBak.objects.create(
                tenant=self.tenant,
                product=self.brood,
                bakdatum=ZATERDAG,
                aantal=1,
                bak_id="bak-0001-abcdef",
                afgerond_op=NU,
            )
        with self.assertRaises(IntegrityError), transaction.atomic():
            GemeldeBak.objects.create(
                tenant=self.tenant,
                product=self.brood,
                bakdatum=ZATERDAG,
                aantal=0,
                bak_id="bak-nul-000001",
                afgerond_op=NU,
            )
