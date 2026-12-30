"""Arch-tests: bewaak service-deur voor prijs-writes (ADR-0006 Regel 4).

Faalt loud als toekomstige code direct `ProductPrice.objects.create/save/
update/update_or_create` aanroept buiten de witte lijst. Toekomstige writers
moeten via `products.services.pricing_write.set_product_price` of expliciet
toegevoegd worden aan de witte lijst (met motivering in commit-bericht).

Witte lijst is conservatief: alle huidige bekende write-paden zijn opgenomen
om bestaande gedrag niet te breken. Per pad een korte reden. Nieuwe paden:
eerst via service proberen, anders motiveren waarom een uitzondering nodig is.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

from django.test import SimpleTestCase

REPO_ROOT = Path(__file__).resolve().parent.parent

# Exacte file-paden (relatief vanaf repo-root) die direct mogen schrijven.
#: Apps die niet in elke checkout staan; alleen hun whitelistregels mogen dan ontbreken.
_PRIVATE_APPS = frozenset({"onboarding", "landing", "platform_admin", "platform_mail", "linkedin"})

WHITELIST_FILES = frozenset(
    {
        # De officiele service-deur (ADR-0006 Regel 4 single source of truth).
        "products/services/pricing_write.py",
        # Derived-price materialization: berekent en schrijft afgeleide prijzen
        # uit een bron-categorie. Service-niveau, eigen flow.
        "pricing/materialization.py",
        # Onboarding-flow: eenmalig setup-pad bij eerste login. Eigen service.
        "onboarding/services.py",
        "onboarding/views/api.py",
        # Product duplicate-action: copy-pattern (zelfde excl-waarde, geen
        # incl-conversie nodig). Mogelijk later via service refactor.
        "api/views/product_mgmt.py",
        # Settings-view voor batch is_available toggle (geen prijs-wijziging).
        "orders/views_settings.py",
        # Bestelproces-service: setup-helper voor shipping en BTW-categorieen.
        "core/services/bestelproces.py",
        # Recurring shop view: maakt prijzen aan bij recurring-template bewerking.
        "shop/views/recurring.py",
        # Demo/seed tools.
        "core/demo_utils.py",
        # Fictieve demo-catalogus (open-sourcevoorbereiding): zaait vaste demoprijzen.
        "core/services/_fictieve_demo_catalog.py",
        # Payments setup-pad (get_or_create voor automatische shipping-fee prijs).
        "payments/views.py",
        # Products utility met get_or_create-helper voor seeding.
        "products/utils.py",
    }
)

# Path-patterns (substring match) die altijd mogen schrijven.
WHITELIST_PATTERNS = (
    "/tests",
    "/migrations/",
    "/management/commands/",
    "test_",
)

# Regex voor write-aanroepen op ProductPrice.
WRITE_PATTERN = re.compile(
    r"ProductPrice\.objects\.(create|save|update|update_or_create|get_or_create)\b"
)


def _is_whitelisted(rel_path: str) -> bool:
    """Match relatief pad tegen WHITELIST_FILES of WHITELIST_PATTERNS."""
    if rel_path in WHITELIST_FILES:
        return True
    return any(pattern in rel_path for pattern in WHITELIST_PATTERNS)


def _iter_python_files() -> Iterator[Path]:
    """Itereer over alle Python-bronbestanden in de repo (skip cache, venv, node_modules, .claude)."""
    # .claude bevat tooling (skills) en geneste agent-worktrees met repo-kopieen;
    # dat zijn geen bronbestanden van deze repo, dus niet meescannen. Lokaal kan een
    # geneste worktree anders valse violations geven (de centrale tests/architecture_checks
    # sluit .claude om dezelfde reden uit).
    # audit_results is lokale, door git genegeerde bewijsuitvoer (proefservers en scripts);
    # ook mypy slaat die map over.
    skip_dirs = {
        ".git",
        "__pycache__",
        ".venv",
        "venv",
        "node_modules",
        ".mypy_cache",
        ".claude",
        "audit_results",
    }
    for path in REPO_ROOT.rglob("*.py"):
        if any(part in skip_dirs for part in path.parts):
            continue
        yield path


class ServiceGuardTests(SimpleTestCase):
    """Arch-tests voor service-laag-discipline rond ProductPrice-writes."""

    def test_no_direct_productprice_writes_outside_whitelist(self) -> None:
        """Faalt als nieuwe code direct ProductPrice.objects.create/save/update aanroept."""
        violations: list[str] = []
        for path in _iter_python_files():
            rel = str(path.relative_to(REPO_ROOT))
            if _is_whitelisted(rel):
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for lineno, line in enumerate(content.splitlines(), start=1):
                if WRITE_PATTERN.search(line):
                    violations.append(f"{rel}:{lineno}: {line.strip()}")
        self.assertEqual(
            violations,
            [],
            "Directe ProductPrice writes buiten witte lijst gevonden. "
            "Gebruik `products.services.pricing_write.set_product_price` of "
            "voeg het pad toe aan WHITELIST_FILES met motivering in commit-bericht.\n\n"
            + "\n".join(violations),
        )

    def test_whitelist_files_exist(self) -> None:
        """Elke WHITELIST_FILES entry bestaat in de repo (anders is de lijst stale)."""
        # Een private app (onboarding) hoeft niet in de checkout te staan: zonder zijn apps.py
        # telt zijn regel niet.
        missing = [
            path
            for path in WHITELIST_FILES
            if not (REPO_ROOT / path).is_file()
            and not (
                path.split("/", 1)[0] in _PRIVATE_APPS
                and not (REPO_ROOT / path.split("/", 1)[0] / "apps.py").is_file()
            )
        ]
        self.assertEqual(
            missing,
            [],
            f"WHITELIST_FILES bevat niet-bestaande paden: {missing}. "
            f"Update de lijst na file-renames.",
        )

    def test_pricing_write_service_is_canonical(self) -> None:
        """De officiele service-deur bestaat en heeft set_product_price."""
        service_path = REPO_ROOT / "products" / "services" / "pricing_write.py"
        self.assertTrue(service_path.is_file(), "Service-deur bestaat niet")
        content = service_path.read_text(encoding="utf-8")
        self.assertIn(
            "def set_product_price",
            content,
            "set_product_price functie moet bestaan in pricing_write.py",
        )
