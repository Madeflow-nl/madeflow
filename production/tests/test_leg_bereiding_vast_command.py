"""Het periodieke commando dat bereidingen vastlegt."""

from __future__ import annotations

from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import SimpleTestCase


class LegBereidingVastCommandTests(SimpleTestCase):
    def test_commando_roept_de_service_aan_en_meldt_het_aantal(self) -> None:
        uit = StringIO()
        with mock.patch(
            "production.management.commands.leg_bereiding_vast.leg_openstaande_vast",
            return_value=2,
        ) as service:
            call_command("leg_bereiding_vast", stdout=uit)
        service.assert_called_once_with()
        self.assertIn("Bereidingen vastgelegd: 2", uit.getvalue())
