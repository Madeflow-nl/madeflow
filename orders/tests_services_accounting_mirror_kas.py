"""Boekhoudspiegel voor de kas (PLAN_KASLADES COMMIT_7)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from kassa.models import Kastelling
from kassa.tests_kastelling_model import TELMOMENT, maak_telling
from orders.models import DailyRevenue
from orders.services.accounting_mirror_kas import KLOPT, VERSCHIL, toets_ketting, toets_telling
from orders.services.accounting_mirror_replay import NotATestTenant, replay_telling


class KasToetsTests(MadeFlowTestCase):
    def _dagomzet(self, dag: date, contant: str) -> None:
        DailyRevenue.objects.create(
            tenant=self.tenant,
            date=dag,
            total_incl_vat=Decimal(contant),
            payment_breakdown=[{"method": "contant", "amount": contant}],
        )

    def test_telling_klopt_als_de_dagomzet_hetzelfde_contant_zag(self) -> None:
        telling = maak_telling(self.tenant)  # systeem 568,38 over 1 t/m 7 juli
        self._dagomzet(date(2026, 7, 2), "500.00")
        self._dagomzet(date(2026, 7, 7), "68.38")
        self.assertEqual(toets_telling(self.tenant, telling, None).status, KLOPT)

    def test_schuif_aan_de_rand_valt_over_de_ketting_weg(self) -> None:
        eerste = maak_telling(self.tenant)
        tweede = Kastelling.objects.create(
            tenant=self.tenant,
            geteld_op=TELMOMENT + timedelta(days=7),
            periode_start=date(2026, 7, 8),
            periode_eind=date(2026, 7, 14),
            totaal_geteld=Decimal("290.83"),
            startbedrag=eerste.restbedrag,
            bankafdracht=Decimal("0"),
            restbedrag=Decimal("290.83"),
            systeem_kasgeld=Decimal("100.00"),
            verwacht_in_la=eerste.restbedrag + Decimal("100.00"),
            verschil=Decimal("0"),
        )
        self._dagomzet(date(2026, 7, 7), "558.38")  # 10 euro telde de telling al in juli 7
        self._dagomzet(date(2026, 7, 8), "110.00")
        uitslag, rest = toets_ketting(self.tenant)
        self.assertEqual([t.status for t in uitslag], [VERSCHIL, VERSCHIL])
        self.assertEqual(rest, Decimal("0"))
        self.assertEqual(uitslag[1].telling, tweede.pk)

    def test_ketting_breuk_wordt_gemeld(self) -> None:
        eerste = maak_telling(self.tenant)
        tweede = maak_telling(
            self.tenant, geteld_op=datetime(2026, 7, 14, 18, 0, tzinfo=TELMOMENT.tzinfo)
        )
        toets = toets_telling(self.tenant, tweede, eerste)
        self.assertTrue(any("rest van de vorige" in line for line in toets.lines))


class ReplayTellingTests(MadeFlowTestCase):
    def test_alleen_in_een_testbakkerij_en_geteld_nu(self) -> None:
        bron = maak_telling(self.tenant)
        with self.assertRaises(NotATestTenant):
            replay_telling(bron, self.tenant)
        doel = Tenant.objects.create(name="SnelStart Test", slug="snelstart-test")
        kopie = replay_telling(bron, doel)
        self.assertEqual(
            (kopie.tenant, kopie.bankafdracht, kopie.verschil),
            (doel, Decimal("500.00"), Decimal("-12.35")),
        )
        self.assertGreater(kopie.geteld_op, bron.geteld_op)
