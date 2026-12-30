"""Guard: geen agent-view of agent-domein raakt de rode lijst (ADR-0019 Regel 2).

Faalt als een module achter ``/api/v1/agent/`` een rode module importeert, of als een route met
scope ``beheer`` schrijft zonder ``agent_actie``.
"""

from __future__ import annotations

import ast
import inspect
import pkgutil
from importlib import import_module
from pathlib import Path

from django.test import SimpleTestCase
from django.urls import URLPattern

import api.agent_domeinen
from api.models import AgentScope
from api.services.rode_lijst import is_rode_module
from api.urls_agent import urlpatterns

# Modules die bij hun eigen taak rode modules mogen gebruiken (sleutelbeheer zelf).
UITZONDERINGEN = {"api.views.agent_base", "api.authentication.agent_token"}


def _imports(module_naam: str) -> set[str]:
    bron = Path(inspect.getfile(import_module(module_naam))).read_text(encoding="utf-8")
    gevonden: set[str] = set()
    for node in ast.walk(ast.parse(bron)):
        if isinstance(node, ast.Import):
            gevonden.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            gevonden.add(node.module)
    return gevonden


def _agent_modules() -> set[str]:
    modules = {
        p.callback.view_class.__module__  # type: ignore[attr-defined]
        for p in urlpatterns
        if isinstance(p, URLPattern)
    }
    for info in pkgutil.iter_modules(api.agent_domeinen.__path__):
        modules.add(f"api.agent_domeinen.{info.name}")
    modules.add("api.agent_domeinen")
    return modules - UITZONDERINGEN


class AgentRodeLijstGuardTests(SimpleTestCase):
    def test_geen_agent_module_importeert_iets_van_de_rode_lijst(self) -> None:
        overtredingen = sorted(
            f"{module} importeert {naam}"
            for module in _agent_modules()
            for naam in _imports(module)
            if is_rode_module(naam)
        )
        self.assertEqual(overtredingen, [])

    def test_elke_schrijvende_beheer_route_loopt_door_agent_actie(self) -> None:
        for patroon in urlpatterns:
            view = patroon.callback.view_class
            if getattr(view, "agent_scope", None) != AgentScope.BEHEER:
                continue
            if not getattr(view, "agent_schrijft", False):
                continue
            with self.subTest(view=view.__name__):
                self.assertIn("agent_actie.", inspect.getsource(view))
