"""Tests voor de aansluit-berekening (COMMIT_7): de drie-statussen-lat.

Payouts worden direct met de aansluit-inputs aangemaakt (de ophaal-service is in
``tests_payout_sync.py`` gedekt); hier draait het om de classificatie + alert.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from django.utils import timezone

from alerts.models import Alert
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from payments.models import MolliePayout
from payments.payout_classify import classify_payout, classify_payouts_for_tenant


class PayoutClassifyTests(TwoTenantTestCase):
    def _payout(
        self,
        *,
        sid: str = "stl_1",
        status: str = MolliePayout.STATUS_PAIDOUT,
        net: str,
        cost: str = "0.00",
        matched: str = "0.00",
        facturen: str = "0.00",
        buiten: str = "0.00",
        refunds: str = "0.00",
        chargebacks: str = "0.00",
        tenant: Any = None,
    ) -> MolliePayout:
        return MolliePayout.objects.create(
            tenant=tenant or self.tenant,
            settlement_id=sid,
            status=status,
            net_amount=Decimal(net),
            cost_amount=Decimal(cost),
            periods={
                "reconciliation": {
                    "matched_settlement": matched,
                    "matched_facturen": facturen,
                    "buiten_periode": buiten,
                    "refunds": refunds,
                    "chargebacks": chargebacks,
                }
            },
        )

    def _open_alert(self, tenant: Any = None) -> Any:
        return Alert.objects.filter(
            tenant=tenant or self.tenant, alert_type="payout_mismatch", is_read=False
        ).first()

    def test_sluit_exact(self) -> None:
        p = self._payout(net="48.50", cost="1.50", matched="50.00")
        classify_payout(p)
        self.assertEqual(p.reconciliation_status, MolliePayout.RECON_SLUIT)
        self.assertEqual(p.unexplained_amount, Decimal("0.00"))

    def test_two_cents_within_tolerance_sluit(self) -> None:
        p = self._payout(net="48.52", cost="1.50", matched="50.00")  # restverschil +0,02
        classify_payout(p)
        self.assertEqual(p.reconciliation_status, MolliePayout.RECON_SLUIT)

    def test_three_cents_onverklaard(self) -> None:
        p = self._payout(net="48.53", cost="1.50", matched="50.00")  # restverschil +0,03
        classify_payout(p)
        self.assertEqual(p.reconciliation_status, MolliePayout.RECON_ONVERKLAARD)
        self.assertEqual(p.unexplained_amount, Decimal("0.03"))

    def test_refund_is_bijzonderheden(self) -> None:
        p = self._payout(net="48.50", cost="1.50", matched="100.00", refunds="-50.00")
        classify_payout(p)
        self.assertEqual(p.reconciliation_status, MolliePayout.RECON_BIJZONDERHEDEN)
        self.assertIn("refunds", p.explained_lines)

    def test_chargeback_is_bijzonderheden(self) -> None:
        p = self._payout(net="43.50", cost="1.50", matched="100.00", chargebacks="-55.00")
        classify_payout(p)
        self.assertEqual(p.reconciliation_status, MolliePayout.RECON_BIJZONDERHEDEN)

    def test_buiten_periode_is_bijzonderheden(self) -> None:
        p = self._payout(net="68.50", cost="1.50", matched="50.00", buiten="20.00")
        classify_payout(p)
        self.assertEqual(p.reconciliation_status, MolliePayout.RECON_BIJZONDERHEDEN)
        self.assertIn("buiten_periode", p.explained_lines)

    def test_costs_alone_do_not_trigger_bijzonderheden(self) -> None:
        # Mollie-kosten zijn normaal; alleen kosten -> sluit (niet bijzonderheden).
        p = self._payout(net="48.50", cost="1.50", matched="50.00")
        classify_payout(p)
        self.assertEqual(p.reconciliation_status, MolliePayout.RECON_SLUIT)
        self.assertIn("kosten", p.explained_lines)

    def test_alleen_facturen_sluit(self) -> None:
        # Payout met alleen betaalde facturen (geen buiten-periode) -> sluit, met
        # 'facturen' in het detail (transparantie, zoals 'kosten').
        p = self._payout(net="138.00", facturen="138.00")
        classify_payout(p)
        self.assertEqual(p.reconciliation_status, MolliePayout.RECON_SLUIT)
        self.assertEqual(p.explained_lines.get("facturen"), "138.00")
        self.assertNotIn("buiten_periode", p.explained_lines)

    def test_mix_order_en_factuur_sluit(self) -> None:
        # Webshop-order + factuur samen = netto -> sluit.
        p = self._payout(net="188.00", matched="50.00", facturen="138.00")
        classify_payout(p)
        self.assertEqual(p.reconciliation_status, MolliePayout.RECON_SLUIT)

    def test_facturen_triggeren_geen_bijzonderheden(self) -> None:
        # Alleen factuur-omzet mag nooit als 'bijzonderheid' tellen.
        p = self._payout(net="138.00", facturen="138.00")
        classify_payout(p)
        self.assertNotEqual(p.reconciliation_status, MolliePayout.RECON_BIJZONDERHEDEN)

    def test_echt_onbekende_betaling_blijft_bijzonderheden(self) -> None:
        # Factuur naast een écht buiten-periode-bedrag -> nog steeds bijzonderheden
        # (om de niet-factuur-rest), maar de factuur staat wél als herkende regel.
        p = self._payout(net="158.00", facturen="138.00", buiten="20.00")
        classify_payout(p)
        self.assertEqual(p.reconciliation_status, MolliePayout.RECON_BIJZONDERHEDEN)
        self.assertIn("buiten_periode", p.explained_lines)
        self.assertIn("facturen", p.explained_lines)

    def test_invariant_bakkerijvorm_blijft_sluiten(self) -> None:
        # KRS-shape: order + factuur + kosten, som == netto. Met de factuur-euro's
        # als matched_facturen -> SLUIT, 0 onverklaard.
        nieuw = self._payout(
            sid="nieuw", net="336.50", cost="1.50", matched="200.00", facturen="138.00"
        )
        classify_payout(nieuw)
        self.assertEqual(nieuw.reconciliation_status, MolliePayout.RECON_SLUIT)
        self.assertEqual(nieuw.unexplained_amount, Decimal("0.00"))
        # Invariant: dezelfde euro's als buiten_periode (de oude bucket, vóór
        # payout-match) geven exact hetzelfde restverschil - 0 onverklaard. De relabel
        # verandert de rekensom niet, alleen de status (toen: bijzonderheden).
        oud = self._payout(sid="oud", net="336.50", cost="1.50", matched="200.00", buiten="138.00")
        classify_payout(oud)
        self.assertEqual(oud.unexplained_amount, Decimal("0.00"))
        self.assertEqual(oud.reconciliation_status, MolliePayout.RECON_BIJZONDERHEDEN)

    def test_open_settlement_is_onderweg_no_alert(self) -> None:
        self._payout(sid="stl_open", status=MolliePayout.STATUS_OPEN, net="0.00")
        summary = classify_payouts_for_tenant(self.tenant)
        self.assertEqual(summary.onderweg, 1)
        self.assertIsNone(self._open_alert())

    def test_onverklaard_creates_alert(self) -> None:
        self._payout(net="90.00", cost="1.50", matched="100.00")  # restverschil -8,50
        summary = classify_payouts_for_tenant(self.tenant)
        self.assertEqual(summary.onverklaard, 1)
        alert = self._open_alert()
        self.assertIsNotNone(alert)
        assert alert is not None
        self.assertIn("1 uitbetaling", alert.title)
        self.assertIn("8,50", alert.message)
        self.assertEqual(alert.link, "/orders/rapportage/uitbetalingen/")

    def test_rerun_resolves_and_closes_alert(self) -> None:
        p = self._payout(net="90.00", cost="1.50", matched="100.00")
        classify_payouts_for_tenant(self.tenant)
        self.assertIsNotNone(self._open_alert())
        # Nieuwe data: nu sluit het wel.
        p.net_amount = Decimal("98.50")
        p.save(update_fields=["net_amount"])
        classify_payouts_for_tenant(self.tenant)
        p.refresh_from_db()
        self.assertEqual(p.reconciliation_status, MolliePayout.RECON_SLUIT)
        self.assertIsNone(self._open_alert())

    def test_other_tenant_onverklaard_not_counted(self) -> None:
        self._payout(net="90.00", cost="1.50", matched="100.00", tenant=self.other_tenant)
        summary = classify_payouts_for_tenant(self.tenant)
        self.assertEqual(summary.onverklaard, 0)
        self.assertIsNone(self._open_alert())


class PayoutEscalationTests(FrozenTimeMixin, TwoTenantTestCase):
    """Escalatie-drempels (tijd bevroren op wo 2026-05-06 voor een vast kalenderjaar)."""

    def _onverklaard(
        self, *, sid: str, month: int, unexplained: str = "30.00", tenant: Any = None
    ) -> MolliePayout:
        # net=unexplained met matched/cost 0 -> restverschil = unexplained -> onverklaard.
        return self._make(sid=sid, year=2026, month=month, net=unexplained, tenant=tenant)

    def _sluit(self, *, sid: str, month: int, tenant: Any = None) -> MolliePayout:
        return self._make(sid=sid, year=2026, month=month, net="0.00", tenant=tenant)

    def _make(
        self, *, sid: str, year: int, month: int, net: str, tenant: Any = None
    ) -> MolliePayout:
        return MolliePayout.objects.create(
            tenant=tenant or self.tenant,
            settlement_id=sid,
            status=MolliePayout.STATUS_PAIDOUT,
            net_amount=Decimal(net),
            cost_amount=Decimal("0.00"),
            settled_at=timezone.make_aware(datetime(year, month, 1, 12, 0)),
            periods={
                "reconciliation": {
                    "matched_settlement": "0.00",
                    "buiten_periode": "0.00",
                    "refunds": "0.00",
                    "chargebacks": "0.00",
                }
            },
        )

    def _alert(self) -> Any:
        return Alert.objects.filter(
            tenant=self.tenant, alert_type="payout_mismatch", is_read=False
        ).first()

    def test_two_consecutive_onverklaard_escalates(self) -> None:
        self._onverklaard(sid="p1", month=3, unexplained="5.00")
        self._onverklaard(sid="p2", month=4, unexplained="5.00")
        classify_payouts_for_tenant(self.tenant)
        alert = self._alert()
        assert alert is not None
        self.assertIn("Patroon", alert.title)

    def test_cumulative_over_25_escalates(self) -> None:
        # Meest recente sluit, oudere onverklaard 30 -> geen 2-op-rij, wél cumulatief >25.
        self._onverklaard(sid="old", month=2, unexplained="30.00")
        self._sluit(sid="new", month=4)
        classify_payouts_for_tenant(self.tenant)
        alert = self._alert()
        assert alert is not None
        self.assertIn("Patroon", alert.title)

    def test_single_small_onverklaard_not_escalated(self) -> None:
        self._onverklaard(sid="p1", month=4, unexplained="5.00")
        classify_payouts_for_tenant(self.tenant)
        alert = self._alert()
        assert alert is not None
        self.assertNotIn("Patroon", alert.title)

    def test_previous_year_not_counted(self) -> None:
        # Onverklaard 30 in 2025; bevroren jaar 2026 -> cumulatief 2026 = 0, niet geescaleerd.
        self._make(sid="p2025", year=2025, month=12, net="30.00")
        classify_payouts_for_tenant(self.tenant)
        alert = self._alert()
        assert alert is not None
        self.assertNotIn("Patroon", alert.title)

    def test_escalation_never_across_tenants(self) -> None:
        self._onverklaard(sid="b1", month=3, tenant=self.other_tenant)
        self._onverklaard(sid="b2", month=4, tenant=self.other_tenant)
        classify_payouts_for_tenant(self.tenant)  # run voor tenant A (geen payouts)
        self.assertIsNone(self._alert())
