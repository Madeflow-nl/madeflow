"""Tests van de MCP-tools zonder netwerk en zonder het mcp-pakket (een nep-MCPServer).

Draaien: cd tools/madeflow_mcp && PYTHONPATH=. python -m unittest tests/test_server.py
"""

from __future__ import annotations

import inspect
import sys
import types
import unittest
from collections.abc import Callable
from typing import Any
from unittest import mock

from madeflow_mcp.server import bouw_server


class _NepServer:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.tools: dict[str, tuple[Callable[..., str], str]] = {}

    def tool(self, name: str, description: str) -> Callable[[Callable[..., str]], Any]:
        def registreer(functie: Callable[..., str]) -> Callable[..., str]:
            self.tools[name] = (functie, description)
            return functie

        return registreer


def _bouw(client: Any) -> _NepServer:
    nep = types.ModuleType("mcp.server.mcpserver")
    nep.MCPServer = _NepServer  # type: ignore[attr-defined]
    modules = {"mcp": types.ModuleType("mcp"), "mcp.server": types.ModuleType("mcp.server")}
    with mock.patch.dict(sys.modules, {**modules, "mcp.server.mcpserver": nep}):
        server: _NepServer = bouw_server(client)
    return server


class ReceptProductieToolTests(unittest.TestCase):
    """R16d: de tool neemt het batchgewicht (batch_g), niet meer het stuksgewicht."""

    def setUp(self) -> None:
        self.client = mock.Mock()
        self.client.beheer_actie.return_value = {"ok": True}
        self.functie, self.beschrijving = _bouw(self.client).tools["recept_productie_wijzigen"]

    def test_stuurt_batch_g_door(self) -> None:
        self.functie(recept_id=7, batch_g="1250.5", bake_loss="10")
        self.client.beheer_actie.assert_called_once_with(
            "recept_productie_wijzigen", {"recept_id": 7, "batch_g": "1250.5", "bake_loss": "10"}
        )

    def test_geen_parameter_voor_stuksgewicht_of_oud_batchgewicht(self) -> None:
        parameters = inspect.signature(self.functie).parameters
        self.assertIn("batch_g", parameters)
        self.assertNotIn("final_weight", parameters)
        self.assertNotIn("batch_gewicht", parameters)
        self.assertIn("batch_g", self.beschrijving)
        self.assertNotIn("final_weight", self.beschrijving)


if __name__ == "__main__":
    unittest.main()
