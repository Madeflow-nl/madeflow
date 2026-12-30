"""Architectuurtests voor de pinterminal-stekkerdoos (ADR-0020).

Bewaakt de richting van de naad: het model van de pinpoging kent geen aanbieder, de
stekkerdoos kent de kassa niet, en de kassa praat voor een pinbetaling niet rechtstreeks
met Mollie. Zonder deze tests sluipt een directe aanroep ongemerkt terug.
"""

from __future__ import annotations

import ast
from pathlib import Path

from django.test import SimpleTestCase

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Bestand -> verboden importwortels (module of pakket) en verboden namen.
VERBODEN_IMPORTS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    # Het model: pure code, geen aanbieder, geen kassa, geen database of netwerk.
    "payments/pin_attempt.py": (
        frozenset({"kassa", "mollie", "payments.services", "django.db", "requests"}),
        frozenset({"PaymentService"}),
    ),
    # De stekkerdoos: kent geen kassa en geen enkele aanbieder bij naam.
    "payments/terminal_providers.py": (frozenset({"kassa", "mollie"}), frozenset()),
    # Een stekker: mag zijn aanbieder kennen, nooit de kassa.
    "payments/terminal_provider_mollie.py": (frozenset({"kassa"}), frozenset()),
    "payments/terminal_provider_ccv.py": (
        frozenset({"kassa", "mollie", "payments.ccv_fake"}),
        frozenset({"PaymentService"}),
    ),
    # Berichten van en naar CCV: kennen geen kassa, geen andere aanbieder en geen database.
    "payments/ccv_wire.py": (frozenset({"kassa", "mollie", "django.db"}), frozenset()),
    # De CCV-client: praat met CCV, kent de kassa en Mollie niet.
    "payments/ccv_client.py": (frozenset({"kassa", "mollie"}), frozenset({"PaymentService"})),
    # Notificaties van CCV: kennen de kassa, Mollie en de nabootsing niet.
    "payments/ccv_notifications.py": (
        frozenset({"kassa", "mollie", "payments.ccv_fake"}),
        frozenset({"PaymentService"}),
    ),
    # Herstel zonder idempotentie: neutraal, kent geen kassa en geen aanbieder bij naam.
    "payments/services_pos_resolve.py": (
        frozenset({"kassa", "mollie", "payments.pinvandaag_client", "payments.ccv_client"}),
        frozenset({"PaymentService"}),
    ),
    "payments/pinvandaag_cleanup.py": (
        frozenset({"kassa", "mollie", "payments.pinvandaag_fake"}),
        frozenset({"PaymentService"}),
    ),
    "payments/views_pinvandaag_callback.py": (
        frozenset({"kassa", "mollie", "payments.pinvandaag_fake"}),
        frozenset({"PaymentService"}),
    ),
    "payments/terminal_provider_pinvandaag.py": (
        frozenset({"kassa", "mollie", "payments.pinvandaag_fake", "payments.ccv_client"}),
        frozenset({"PaymentService"}),
    ),
    # Berichten en client van Pin Vandaag: kennen geen kassa, geen andere aanbieder en
    # (de berichten) geen database.
    "payments/pinvandaag_wire.py": (
        frozenset({"kassa", "mollie", "django.db", "payments.ccv_wire", "payments.ccv_client"}),
        frozenset(),
    ),
    "payments/pinvandaag_client.py": (
        frozenset({"kassa", "mollie", "payments.ccv_wire", "payments.ccv_client"}),
        frozenset({"PaymentService"}),
    ),
    # Meldingen over een pin: neutraal, kennen geen kassa en geen aanbieder.
    "payments/pin_alerts.py": (frozenset({"kassa", "mollie"}), frozenset({"PaymentService"})),
    "payments/ccv_cleanup.py": (
        frozenset({"kassa", "mollie", "payments.ccv_fake"}),
        frozenset({"PaymentService"}),
    ),
    # De kassa: stoppen en statuscheck lopen via de stekkerdoos.
    "kassa/services/pin_sale.py": (frozenset({"mollie"}), frozenset({"PaymentService"})),
    "kassa/views_pin_terminal.py": (frozenset({"mollie"}), frozenset({"PaymentService"})),
}


def find_forbidden_imports(
    source: str, verboden_modules: frozenset[str], verboden_namen: frozenset[str]
) -> list[str]:
    """Geef elke import (ook binnen een functie) die een verboden module of naam raakt."""

    def raakt(module: str) -> bool:
        return any(
            module == wortel or module.startswith(wortel + ".") for wortel in verboden_modules
        )

    treffers: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            treffers += [f"import {alias.name}" for alias in node.names if raakt(alias.name)]
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if raakt(module):
                treffers.append(f"from {module} import ...")
                continue
            treffers += [
                f"from {module} import {alias.name}"
                for alias in node.names
                if alias.name in verboden_namen or raakt(f"{module}.{alias.name}")
            ]
    return treffers


class PinterminalNaadTests(SimpleTestCase):
    def test_naad_wordt_nergens_omzeild(self) -> None:
        overtredingen: list[str] = []
        for rel_path, (modules, namen) in VERBODEN_IMPORTS.items():
            source = (PROJECT_ROOT / rel_path).read_text(encoding="utf-8")
            overtredingen += [
                f"{rel_path}: {treffer}"
                for treffer in find_forbidden_imports(source, modules, namen)
            ]
        self.assertEqual(
            overtredingen,
            [],
            "De pinterminal-naad (ADR-0020) wordt omzeild; laat de aanroep via "
            "payments/terminal_providers.py lopen:\n" + "\n".join(overtredingen),
        )

    def test_self_detecteert_directe_mollie_import(self) -> None:
        source = "from mollie.api.error import UnprocessableEntityError\n"
        self.assertEqual(
            find_forbidden_imports(source, frozenset({"mollie"}), frozenset()),
            ["from mollie.api.error import ..."],
        )

    def test_self_detecteert_verboden_naam_en_import_binnen_functie(self) -> None:
        source = "def f():\n    from payments.services import PaymentService\n    return PaymentService\n"
        self.assertEqual(
            find_forbidden_imports(source, frozenset({"mollie"}), frozenset({"PaymentService"})),
            ["from payments.services import PaymentService"],
        )

    def test_self_detecteert_submodule_via_from_import(self) -> None:
        source = "from kassa.services import pin_sale\nimport kassa.models\n"
        self.assertEqual(
            find_forbidden_imports(source, frozenset({"kassa"}), frozenset()),
            ["from kassa.services import ...", "import kassa.models"],
        )

    def test_self_laat_toegestane_imports_met_rust(self) -> None:
        source = (
            "from payments.terminal_providers import reference_of\n"
            "from payments.services_terminal import POS_METHOD\n"
            "import kassabon\n"
        )
        self.assertEqual(
            find_forbidden_imports(
                source, frozenset({"mollie", "kassa"}), frozenset({"PaymentService"})
            ),
            [],
        )
