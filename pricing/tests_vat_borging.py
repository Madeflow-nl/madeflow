"""Borging: ``pricing.vat`` is de ENIGE plek waar btw-over-het-totaal wordt afgerond.

Architectuur-test (AST, geen runtime), zodat een 5e afrondingsplek niet stil kan
insluipen (het herhaalde "drama" uit het btw-afronding-plan). De scan controleert:

1. **Core btw-services** (`invoice_service`, `credit_note_service`, `order_vat`,
   `daily_revenue`) gebruiken GEEN Python-``round()``-builtin. De btw komt per
   tarief uit ``pricing.vat`` (Decimal + ROUND_HALF_UP); een float-``round()`` is
   precies de fout die de providers eerder lieten driften.
2. **Provider factuur/credit-builders** (`push_invoice`, `push_credit_note`,
   `push_booking`, `_build_vat_detail`, `_build_detail_lines`,
   `_build_boekingsregels`) gebruiken GEEN ``round()`` en GEEN ``.quantize()``:
   ze sturen het centrale per-tarief-bedrag uit ``invoice.vat_breakdown`` door.

GRENZEN (bewust NIET geflagd):
- ``pricing/`` zelf is dé afrond-plek (ROUND_HALF_UP via ``CENTS``) en valt buiten
  de scan.
- Per-REGEL prijslogica (``order_create._calculate_line_prices``,
  ``core.demo_utils.demo_line_totals``) mag wel quantizen: dat is de
  display-stuksprijs/grondslag per regel, niet de btw-over-het-totaal.
- ``push_daily_revenue`` in de providers blijft buiten scope: die leest de bevroren
  DailyRevenue-snapshot (dagomzet), niet de factuur-btw. Zie de tripwire over de
  SnelStart-dagomzet-`category_breakdown.tax` in het plan.
"""

from __future__ import annotations

import ast
from pathlib import Path

from django.test import SimpleTestCase

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Core services die de btw aggregeren: btw via pricing.vat, dus geen float-round().
_BTW_CORE_SERVICES = (
    "orders/services/invoice_service.py",
    "orders/services/credit_note_service.py",
    "orders/services/order_vat.py",
    "orders/services/daily_revenue.py",
)

# Modules die btw-regels opbouwen maar NIETS mogen afronden (ook geen .quantize()):
# de verdeling loopt via pricing.vat.allocate_pro_rata.
_NO_ROUNDING_MODULES = (
    "orders/services/accounting_lines.py",
    "orders/services/accounting_vat_check.py",
    # Exact-dagomzet: bedragen komen kant-en-klaar uit de export, hier wordt niets afgerond.
    "orders/services/providers/exact_daily_revenue.py",
    "orders/services/providers/snelstart_daily_revenue.py",
    "orders/services/providers/exact_invoices.py",
)

# Actiekorting (docs/features/actiecodes.md): korting, koers en verzilvering ronden niets zelf
# af; bedragen, verdeling en de BTC/EUR-koers (8 decimalen) komen uit pricing (koude blik 17 nov).
_ACTIEKORTING_MODULES = (
    "payments/btcpay_rate.py",
    "promotions/services/discount.py",
    "promotions/services/quote_discount.py",
    "promotions/services/redemption_discount.py",
    "promotions/services/policy.py",
    "promotions/services/readside.py",
)

_PROVIDER_FILES = (
    "orders/services/providers/moneybird.py",
    "orders/services/providers/moneybird_daily_revenue.py",
    "orders/services/providers/exact.py",
    "orders/services/providers/snelstart.py",
)

# De factuur/credit-paden in de providers: btw uit vat_breakdown, geen herafronding.
# push_daily_revenue is bewust NIET in deze set (dagomzet-snapshot).
_PROVIDER_INVOICE_FUNCS = frozenset(
    {
        "push_invoice",
        "push_credit_note",
        "push_booking",
        "_build_vat_detail",
        "_build_detail_lines",
        "_build_boekingsregels",
        "_build_ledger_details",
        "_build_ledger_detail_lines",
        "build_daily_revenue_details",
        "push_daily_revenue_external",
    }
)


def _round_calls(node: ast.AST) -> list[int]:
    """Regelnummers van Python-``round()``-builtin-calls binnen een AST-node."""
    return [
        n.lineno
        for n in ast.walk(node)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "round"
    ]


def _round_or_quantize_calls(node: ast.AST) -> list[str]:
    """``round()``/``.quantize()``-calls binnen een AST-node (als "naam:regel")."""
    found: list[str] = []
    for n in ast.walk(node):
        if not isinstance(n, ast.Call):
            continue
        func = n.func
        if isinstance(func, ast.Name) and func.id == "round":
            found.append(f"round():{n.lineno}")
        elif isinstance(func, ast.Attribute) and func.attr == "quantize":
            found.append(f".quantize():{n.lineno}")
    return found


def find_btw_rounding_violations(root: Path) -> list[str]:
    """Scan de btw-paden op afronding buiten ``pricing.vat``. Lege lijst = goed."""
    violations: list[str] = []

    for rel in _BTW_CORE_SERVICES:
        tree = ast.parse((root / rel).read_text(encoding="utf-8"))
        for lineno in _round_calls(tree):
            violations.append(
                f"{rel}:{lineno}: round()-builtin in btw-service "
                "(btw moet per tarief via pricing.vat, geen float-round)"
            )

    for rel in _NO_ROUNDING_MODULES:
        tree = ast.parse((root / rel).read_text(encoding="utf-8"))
        for bad in _round_or_quantize_calls(tree):
            violations.append(
                f"{rel}: {bad} in regel-opbouw (verdeling hoort in pricing.vat.allocate_pro_rata)"
            )

    for rel in _ACTIEKORTING_MODULES:
        tree = ast.parse((root / rel).read_text(encoding="utf-8"))
        for bad in _round_or_quantize_calls(tree):
            violations.append(
                f"{rel}: {bad} in actiekorting (afronden via pricing.vat, bv. btc_eur_rate)"
            )

    for rel in _PROVIDER_FILES:
        tree = ast.parse((root / rel).read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef) and fn.name in _PROVIDER_INVOICE_FUNCS:
                for bad in _round_or_quantize_calls(fn):
                    violations.append(
                        f"{rel}::{fn.name}: {bad} in factuur/credit-pad "
                        "(btw moet uit invoice.vat_breakdown komen)"
                    )

    return violations


class BtwBorgingTests(SimpleTestCase):
    """Borgt dat pricing.vat de enige btw-over-totaal-afrond-plek is."""

    def test_no_btw_rounding_outside_pricing(self) -> None:
        violations = find_btw_rounding_violations(_PROJECT_ROOT)
        if violations:
            self.fail(
                "BTW wordt buiten pricing.vat afgerond (5e-afrondingsplek-risico):\n"
                + "\n".join(violations)
            )

    def test_of_test_detects_round_in_provider_invoice(self) -> None:
        """Positief-controle: round() in een push_invoice-functie wordt gevangen."""
        source = "def push_invoice(c, e):\n    return round(1.0, 2)\n"
        tree = ast.parse(source)
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef))
        self.assertIn("round():2", _round_or_quantize_calls(fn))

    def test_of_test_detects_quantize(self) -> None:
        """Positief-controle: .quantize() wordt gevangen."""
        source = 'def push_booking(c, e):\n    return x.quantize(Decimal("0.01"))\n'
        tree = ast.parse(source)
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef))
        self.assertIn(".quantize():2", _round_or_quantize_calls(fn))

    def test_of_test_passes_on_clean_function(self) -> None:
        """Negatief-controle: een Decimal-only functie geeft geen violation."""
        source = "def push_invoice(c, e):\n    return str(Decimal(e['amount']))\n"
        tree = ast.parse(source)
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef))
        self.assertEqual(_round_or_quantize_calls(fn), [])

    def test_of_test_detects_quantize_in_no_rounding_module(self) -> None:
        """Positief-controle: .quantize() op moduleniveau in accounting_lines wordt gevangen."""
        source = 'def build(x):\n    return x.quantize(Decimal("0.01"))\n'
        self.assertIn(".quantize():2", _round_or_quantize_calls(ast.parse(source)))
