"""Querystring-serializer van het scherm "Winkelvoorraad nu"."""

from __future__ import annotations

from datetime import date, timedelta

from api.serializers.winkelstand import WinkelstandQuerySerializer
from core.test_base import FrozenTimeMixin, MadeFlowTestCase

VANDAAG = date(2026, 5, 6)


class WinkelstandQuerySerializerTests(FrozenTimeMixin, MadeFlowTestCase):
    def test_zonder_dag_geldig_en_leeg(self) -> None:
        serializer = WinkelstandQuerySerializer(data={})
        self.assertTrue(serializer.is_valid())
        self.assertNotIn("dag", serializer.validated_data)

    def test_dag_binnen_het_venster(self) -> None:
        dag = VANDAAG + timedelta(days=7)
        serializer = WinkelstandQuerySerializer(data={"dag": dag.isoformat()})
        self.assertTrue(serializer.is_valid())
        self.assertEqual(serializer.validated_data["dag"], dag)

    def test_dag_buiten_het_venster_wordt_geweigerd(self) -> None:
        for dagen in (-8, 8):
            dag = VANDAAG + timedelta(days=dagen)
            serializer = WinkelstandQuerySerializer(data={"dag": dag.isoformat()})
            self.assertFalse(serializer.is_valid())
            self.assertIn("dag", serializer.errors)

    def test_onleesbare_dag_wordt_geweigerd(self) -> None:
        self.assertFalse(WinkelstandQuerySerializer(data={"dag": "morgen"}).is_valid())
