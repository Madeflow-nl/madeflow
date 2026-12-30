"""Tests voor accounts/serializers.py (DRF-buitendeur e-mailvoorkeuren)."""

from __future__ import annotations

from accounts.serializers import EmailVoorkeurenSerializer
from core.test_base import MadeFlowTestCase


class EmailVoorkeurenSerializerTests(MadeFlowTestCase):
    def _data(self, **overrides: object) -> dict[str, object]:
        base: dict[str, object] = {
            "reminder_days": [1, 3],
            "baking_reminder_enabled": True,
            "review_request_enabled": False,
        }
        base.update(overrides)
        return base

    def test_valid_payload(self) -> None:
        serializer = EmailVoorkeurenSerializer(data=self._data())
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["reminder_days"], [1, 3])

    def test_lege_dagenlijst_geldig(self) -> None:
        """Lege lijst = bestelherinnering uit, is geldig."""
        serializer = EmailVoorkeurenSerializer(data=self._data(reminder_days=[]))
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_dag_buiten_bereik_geweigerd(self) -> None:
        serializer = EmailVoorkeurenSerializer(data=self._data(reminder_days=[7]))
        self.assertFalse(serializer.is_valid())
        self.assertIn("reminder_days", serializer.errors)

    def test_verkeerd_type_dag_geweigerd(self) -> None:
        serializer = EmailVoorkeurenSerializer(data=self._data(reminder_days=["ma"]))
        self.assertFalse(serializer.is_valid())
        self.assertIn("reminder_days", serializer.errors)

    def test_onbekend_veld_geweigerd(self) -> None:
        serializer = EmailVoorkeurenSerializer(data=self._data(is_active=False))
        self.assertFalse(serializer.is_valid())

    def test_ontbrekende_toggle_geweigerd(self) -> None:
        data = self._data()
        del data["baking_reminder_enabled"]
        serializer = EmailVoorkeurenSerializer(data=data)
        self.assertFalse(serializer.is_valid())
        self.assertIn("baking_reminder_enabled", serializer.errors)
