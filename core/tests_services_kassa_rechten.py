"""zet_kassa_rechten: de kassarechten van een medewerker (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT)."""

from __future__ import annotations

from django.contrib.auth.models import User

from core.models import ActivityLog, TenantStaff
from core.services.staff_service import zet_kassa_rechten
from core.test_base import MadeFlowTestCase


class ZetKassaRechtenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        kassier = User.objects.create_user(username="sanne", password="x")  # noqa: S106
        self.kassier = TenantStaff.objects.create(
            user=kassier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )

    def _zet(self, **rechten: bool) -> None:
        zet_kassa_rechten(staff=self.kassier, rechten=rechten, changed_by=self.user)

    def test_zet_en_logt_alleen_wat_verandert(self) -> None:
        self._zet(mag_derving=True)
        self.kassier.refresh_from_db()
        self.assertEqual(
            (self.kassier.mag_derving, self.kassier.mag_kastelling, self.kassier.mag_dagrapport),
            (True, False, False),
        )
        log = ActivityLog.objects.get(tenant=self.tenant, action="staff_kassa_rechten_gewijzigd")
        self.assertEqual(list(log.changes), ["mag_derving"])

    def test_niets_veranderd_geen_log(self) -> None:
        self._zet(mag_derving=False)
        self.assertFalse(
            ActivityLog.objects.filter(action="staff_kassa_rechten_gewijzigd").exists()
        )
