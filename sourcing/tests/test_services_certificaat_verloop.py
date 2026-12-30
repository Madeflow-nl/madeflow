"""Tests voor de verloopwaarschuwing van bio-certificaten (docs/features/winkelpaginas.md)."""

from __future__ import annotations

from datetime import date
from io import StringIO

from django.core.management import call_command

from alerts.models import Alert
from alerts.services import AlertService
from core.test_base import AgendaEnBioAanMixin, TwoTenantTestCase
from sourcing.models import Supplier
from sourcing.models_certificaat import BioCertificaat
from sourcing.services.certificaat_verloop import (
    ALERT_TYPE,
    meld_verlopende_certificaten,
    status_van,
    verlopende_certificaten,
)

DAG = date(2026, 11, 2)


class VerloopTests(AgendaEnBioAanMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.landgoud = Supplier.objects.create(tenant=self.tenant, name="Landgoud")

    def _cert(self, nummer: str, tot: date, supplier: Supplier | None = None) -> BioCertificaat:
        return BioCertificaat.objects.create(
            tenant=self.tenant,
            supplier=supplier,
            nummer=nummer,
            geldig_van=date(2025, 1, 1),
            geldig_tot=tot,
        )

    def _open_alerts(self) -> list[Alert]:
        return list(Alert.objects.filter(tenant=self.tenant, alert_type=ALERT_TYPE, is_read=False))

    def test_binnen_zestig_dagen_telt_erop_niet(self) -> None:
        self._cert("A", date(2027, 1, 1), self.landgoud)  # 60 dagen
        self.assertEqual([v.dagen for v in verlopende_certificaten(self.tenant, DAG)], [60])
        BioCertificaat.objects.update(geldig_tot=date(2027, 1, 2))  # 61 dagen
        self.assertEqual(verlopende_certificaten(self.tenant, DAG), [])

    def test_opvolger_maakt_oud_certificaat_onschuldig(self) -> None:
        self._cert("OUD", date(2026, 12, 1), self.landgoud)
        self._cert("NIEUW", date(2029, 1, 1), self.landgoud)
        self.assertEqual(verlopende_certificaten(self.tenant, DAG), [])

    def test_verlopen_zonder_opvolger_telt_mee(self) -> None:
        self._cert("WEG", date(2026, 10, 1))
        verloop = verlopende_certificaten(self.tenant, DAG)
        self.assertEqual(len(verloop), 1)
        self.assertTrue(verloop[0].verlopen)
        self.assertEqual(verloop[0].houder, "je eigen bakkerij")

    def test_melding_wordt_gezet_bijgewerkt_en_gesloten(self) -> None:
        cert = self._cert("A", date(2026, 12, 2), self.landgoud)
        self.assertEqual(meld_verlopende_certificaten(self.tenant, DAG), 1)
        alerts = self._open_alerts()
        self.assertEqual(len(alerts), 1)
        self.assertIn("Landgoud", alerts[0].title)
        self.assertIn("30 dagen", alerts[0].title)
        self.assertEqual(alerts[0].link, "/leveringen/certificaten/")

        meld_verlopende_certificaten(self.tenant, date(2026, 12, 1))
        alerts = self._open_alerts()
        self.assertEqual(len(alerts), 1, "geen tweede melding, de bestaande wordt bijgewerkt")
        self.assertIn("1 dagen", alerts[0].title)

        cert.geldig_tot = date(2029, 1, 1)
        cert.save()
        self.assertEqual(meld_verlopende_certificaten(self.tenant, DAG), 0)
        self.assertEqual(self._open_alerts(), [])

    def test_meerdere_certificaten_in_een_melding(self) -> None:
        self._cert("A", date(2026, 12, 2), self.landgoud)
        self._cert("B", date(2026, 10, 1))
        meld_verlopende_certificaten(self.tenant, DAG)
        alert = self._open_alerts()[0]
        self.assertIn("2 bio-certificaten", alert.title)
        self.assertIn("A", alert.message)
        self.assertIn("B", alert.message)

    def test_andere_tenant_raakt_deze_tenant_niet(self) -> None:
        BioCertificaat.objects.create(
            tenant=self.other_tenant,
            nummer="X",
            geldig_van=date(2025, 1, 1),
            geldig_tot=date(2026, 11, 3),
        )
        self.assertEqual(meld_verlopende_certificaten(self.tenant, DAG), 0)
        self.assertEqual(self._open_alerts(), [])

    def test_melding_is_niet_wegklikbaar(self) -> None:
        self.assertFalse(AlertService.is_dismissible(ALERT_TYPE))

    def test_status_van(self) -> None:
        cert = self._cert("A", date(2027, 6, 1), self.landgoud)
        self.assertEqual(status_van(cert, DAG, None), ("Geldig", "groen"))
        self.assertEqual(status_van(cert, date(2027, 6, 2), None), ("Verlopen", "rood"))
        self.assertEqual(status_van(cert, date(2024, 1, 1), None), ("Nog niet geldig", ""))
        verloop = verlopende_certificaten(self.tenant, date(2027, 5, 1))[0]
        self.assertEqual(
            status_van(cert, date(2027, 5, 1), verloop), ("Verloopt over 31 dagen", "oranje")
        )

    def test_commando_draait_per_tenant(self) -> None:
        self._cert("A", date(2025, 6, 1), self.landgoud)
        uit = StringIO()
        call_command("check_biocertificaten", stdout=uit)
        self.assertIn("1 verlopend", uit.getvalue())
        self.assertEqual(len(self._open_alerts()), 1)
