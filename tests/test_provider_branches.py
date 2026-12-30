"""Bevroren telling van ``provider ==``-takken in de gedeelde laag (ADR-0022).

De gedeelde laag hoort met de afspraak per pakket te praten, niet per pakket te vertakken.
Moneybird en SnelStart zitten nog op hun oude takken; dit getal mag alleen dalen. Verlaag
het als je een tak weghaalt. Wil je er een toevoegen: vul de afspraak in
(``orders/services/providers/contract.py``) in plaats van een tak te maken.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.test import SimpleTestCase

FROZEN_BRANCH_COUNT = 33  # 24 nov 2026: SnelStart op de afspraak (twee takken weg)
_BRANCH = re.compile(r"""provider\s*(==|!=|in\s*\()\s*["(]""")
_ROOT = Path(__file__).resolve().parent.parent
_APPS = ("orders", "core", "payments", "alerts")


def count_provider_branches() -> int:
    total = 0
    for app in _APPS:
        for path in (_ROOT / app).rglob("*.py"):
            parts = path.relative_to(_ROOT).parts
            if "migrations" in parts or path.name.startswith("test"):
                continue
            total += len(_BRANCH.findall(path.read_text(encoding="utf-8")))
    return total


class ProviderBranchTests(SimpleTestCase):
    def test_aantal_takken_per_pakket_stijgt_niet(self) -> None:
        self.assertLessEqual(
            count_provider_branches(),
            FROZEN_BRANCH_COUNT,
            "Nieuwe 'provider =='-tak in de gedeelde laag. Vul de afspraak per pakket in "
            "(ADR-0022) in plaats van te vertakken.",
        )

    def test_telling_herkent_een_tak(self) -> None:
        self.assertEqual(len(_BRANCH.findall('if config.provider == "exact":')), 1)
        self.assertEqual(len(_BRANCH.findall('if provider in ("moneybird", "exact"):')), 1)
        self.assertEqual(len(_BRANCH.findall("provider_for(config)")), 0)
