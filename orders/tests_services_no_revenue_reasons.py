"""Tests: de bakkerij beheert haar eigen redenen voor "Geen omzet"."""

from __future__ import annotations

from core.models import ActivityLog, Tenant
from core.test_base import MadeFlowTestCase
from orders.models import NoRevenueReason
from orders.models.no_revenue import DEFAULT_REASONS
from orders.services import no_revenue_reasons as reasons
from orders.services import order_settlement as settlement


class NoRevenueReasonServiceTests(MadeFlowTestCase):
    def test_all_reasons_maakt_de_standaardlijst_en_toont_ook_uitgezette(self) -> None:
        lijst = list(reasons.all_reasons(self.tenant))
        self.assertEqual([r.name for r in lijst], list(DEFAULT_REASONS))
        reasons.set_active(lijst[0], False, actor=self.user)
        self.assertEqual(reasons.all_reasons(self.tenant).count(), len(DEFAULT_REASONS))
        self.assertNotIn(lijst[0], settlement.reasons_for(self.tenant))

    def test_save_reason_voegt_achteraan_toe_en_logt(self) -> None:
        reasons.all_reasons(self.tenant)
        nieuw = reasons.save_reason(self.tenant, "  Proefbrood ", actor=self.user)
        self.assertEqual(nieuw.name, "Proefbrood")
        self.assertEqual(reasons.all_reasons(self.tenant).last(), nieuw)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="no_revenue_reason_changed", target_id=nieuw.pk
            ).exists()
        )

    def test_save_reason_hernoemt(self) -> None:
        gift = reasons.all_reasons(self.tenant).get(name="Gift")
        reasons.save_reason(self.tenant, "Schenking", actor=self.user, reason=gift)
        gift.refresh_from_db()
        self.assertEqual(gift.name, "Schenking")

    def test_save_reason_weigert_leeg_en_dubbel(self) -> None:
        gift = reasons.all_reasons(self.tenant).get(name="Gift")
        with self.assertRaises(reasons.ReasonError):
            reasons.save_reason(self.tenant, "  ", actor=self.user)
        with self.assertRaises(reasons.ReasonError):
            reasons.save_reason(self.tenant, "gift", actor=self.user)
        # Dezelfde naam opnieuw opslaan op de reden zelf is geen dubbele.
        reasons.save_reason(self.tenant, "Gift", actor=self.user, reason=gift)

    def test_dezelfde_naam_mag_bij_een_andere_bakkerij(self) -> None:
        andere = Tenant.objects.create(name="Andere", slug="andere-redenen")
        reasons.save_reason(andere, "Gift", actor=self.user)
        reasons.all_reasons(self.tenant)
        self.assertEqual(NoRevenueReason.objects.filter(name="Gift").count(), 2)

    def test_set_active_zet_uit_en_weer_aan(self) -> None:
        gift = reasons.all_reasons(self.tenant).get(name="Gift")
        reasons.set_active(gift, False, actor=self.user)
        gift.refresh_from_db()
        self.assertFalse(gift.is_active)
        reasons.set_active(gift, True, actor=self.user)
        gift.refresh_from_db()
        self.assertTrue(gift.is_active)
