"""COMMIT_6h: een bevinding telt alleen zolang haar pakket gekoppeld is (koude blik 6g en 6h)."""

from __future__ import annotations

from datetime import date, datetime

from django.utils import timezone

from orders.models import AccountingDriftFinding, DriftStatus, RecordType
from orders.services.accounting_disconnect import disconnect
from orders.services.accounting_drift import (
    drift_findings_for_screen,
    summarize_drift_counts_from_findings,
)
from orders.tests_services_accounting_disconnect import DisconnectBase


class EindtoetsNaWisselTests(DisconnectBase):
    def setUp(self) -> None:
        super().setUp()
        AccountingDriftFinding.objects.create(
            tenant=self.tenant,
            record_type=RecordType.EXACT_MONTH,
            record_id=202610,
            record_date=date(2026, 10, 1),
            label="oktober 2026",
            status=DriftStatus.UNCHECKED,
            detail="Niet uitgevoerd: geen toegang.",
            checked_at=timezone.make_aware(datetime(2026, 11, 2, 3, 0)),
        )

    def _counted(self) -> tuple[int, int]:
        summary = summarize_drift_counts_from_findings(self.tenant)
        return summary.unchecked, len(drift_findings_for_screen(self.tenant)[0])

    def test_telt_zolang_exact_gekoppeld_is(self) -> None:
        self.assertEqual(self._counted(), (1, 1))

    def test_telt_niet_meer_na_wissel_naar_moneybird(self) -> None:
        disconnect(self.tenant, self.user)
        self._reconnect("moneybird")
        self.assertEqual(self._counted(), (0, 0))

    def test_telt_weer_na_opnieuw_koppelen_van_exact(self) -> None:
        disconnect(self.tenant, self.user)
        self._reconnect("exact")
        self.assertEqual(self._counted(), (1, 1))


class MoneybirdNaWisselTests(DisconnectBase):
    """Spiegel van de Exact-eindtoets: een Moneybird-bakkerij stapt over naar Exact (koude blik 6h)."""

    def setUp(self) -> None:
        super().setUp()
        from alerts.models import Alert

        self._reconnect("moneybird")
        AccountingDriftFinding.objects.create(
            tenant=self.tenant,
            record_type=RecordType.VAT_REPORT,
            record_id=202610,
            record_date=date(2026, 10, 1),
            label="btw oktober 2026",
            status=DriftStatus.UNCHECKED,
            detail="Niet gecontroleerd: Moneybird gaf geen antwoord.",
            checked_at=timezone.make_aware(datetime(2026, 11, 2, 3, 0)),
        )
        self.bell = Alert.objects.create(
            tenant=self.tenant, alert_type="accounting_drift_detected", title="Controle"
        )

    def _counted(self) -> tuple[int, int]:
        summary = summarize_drift_counts_from_findings(self.tenant)
        return summary.unchecked, len(drift_findings_for_screen(self.tenant)[0])

    def test_telt_zolang_moneybird_gekoppeld_is(self) -> None:
        self.assertEqual(self._counted(), (1, 1))

    def test_na_wissel_naar_exact_telt_hij_niet_en_de_bel_is_dicht(self) -> None:
        disconnect(self.tenant, self.user)
        self._reconnect("exact")
        self.assertEqual(self._counted(), (0, 0))
        self.bell.refresh_from_db()
        self.assertTrue(self.bell.is_read)
