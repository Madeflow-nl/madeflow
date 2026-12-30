"""Tests voor de pinterminal-serializer-buitendeuren (mollie-pinterminal).

``DeviceTerminalSerializer`` (COMMIT_6): terminal-tenant-binding (een terminal van
een andere tenant → 400, geen cross-tenant-lek) en wissen via ``null``.
``PinTerminalStartSerializer`` (COMMIT_7): de buitendeur voor ``pin_start`` — lege
mandje-regels of een ontbrekende idempotency-key → 400. De views die deze
serializers gebruiken staan in ``tests_device_terminal`` (set) / COMMIT_8 (pin).
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa.serializers import DeviceTerminalSerializer, PinTerminalStartSerializer
from orders.models.location import PickupLocation
from payments.models import MollieTerminal


class DeviceTerminalSerializerTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.terminal = MollieTerminal.objects.create(
            tenant=self.tenant, location=self.location, mollie_terminal_id="term_1"
        )

    def _serializer(self, terminal: object) -> DeviceTerminalSerializer:
        return DeviceTerminalSerializer(
            data={"terminal": terminal},
            context={"request": SimpleNamespace(tenant=self.tenant)},
        )

    def test_eigen_terminal_valideert_naar_instance(self) -> None:
        serializer = self._serializer(self.terminal.pk)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["terminal"], self.terminal)

    def test_null_wist_de_keuze(self) -> None:
        serializer = self._serializer(None)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertIsNone(serializer.validated_data["terminal"])

    def test_andere_tenant_terminal_geweigerd(self) -> None:
        other_location = PickupLocation.objects.create(tenant=self.other_tenant, name="Andere")
        ander = MollieTerminal.objects.create(
            tenant=self.other_tenant, location=other_location, mollie_terminal_id="term_ander"
        )
        serializer = self._serializer(ander.pk)
        self.assertFalse(serializer.is_valid())
        self.assertIn("terminal", serializer.errors)


class PinTerminalStartSerializerTests(MadeFlowTestCase):
    """Buitendeur voor ``pin_start``: shape-validatie van mandje + idempotency-key."""

    def _serializer(self, data: dict[str, object]) -> PinTerminalStartSerializer:
        return PinTerminalStartSerializer(data=data)

    def test_geldige_payload_valideert(self) -> None:
        serializer = self._serializer(
            {"lines": [{"product_id": 1, "quantity": 1}], "idempotency_key": str(uuid4())}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_lege_regels_geweigerd(self) -> None:
        serializer = self._serializer({"lines": [], "idempotency_key": str(uuid4())})
        self.assertFalse(serializer.is_valid())
        self.assertIn("lines", serializer.errors)

    def test_ontbrekende_idempotency_key_geweigerd(self) -> None:
        serializer = self._serializer({"lines": [{"product_id": 1, "quantity": 1}]})
        self.assertFalse(serializer.is_valid())
        self.assertIn("idempotency_key", serializer.errors)
