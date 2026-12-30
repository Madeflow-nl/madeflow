"""Architecture meta-tests voor Tier 1.4.

Asserteert structurele invarianten op de codebase. Dit is het systeem-
afgedwongen vangnet dat niet van een enkele actor afhangt (ADR-0001,
ADR-0002).

Commit A: file-size baseline check + test-of-test.
Commit B: DRF permission_classes check + test-of-test (deze commit).
Commit C (later): POST view heeft Form/Serializer referentie. Uitgesteld
tot na Tier 2.6 zodat de whitelist beheersbaar is (zie plan-amendement
commit 7809c90a).

De helper-functies en constants staan in ``tests/architecture_checks.py``
zodat dit test-bestand zelf onder het 400-regel budget blijft.

Zie ``docs/plans/PLAN_REBUILD_UITVOERING.md`` Tier 1.4 voor de volledige
scope en volgorde, en ADR-0007 voor het backstop + worklist mechanisme. Zie
``tests/architecture_baseline.json`` voor de size-backstops, exemptions en
de worklist met legacy god-files.
"""

from __future__ import annotations

import ast
import subprocess
import tempfile
from pathlib import Path

from django.test import TestCase

from core.test_base import vereist_app
from tests.architecture_checks import (
    BASELINE_PATH,
    CREATE_ORDER_ACCOUNTLESS_ALLOWED,
    PROJECT_ROOT,
    SIZE_VIOLATION_HELP,
    check_size_violations,
    find_create_order_without_account,
    find_drf_permission_violations,
    find_weekday_dependent_clock_in_tests,
    load_baseline,
    load_determinism_allowlist,
)


class FileSizeBudgetTests(TestCase):
    """Verifieert dat geen file zijn size-backstop overschrijdt.

    Budget per file:
    - ``default_max_lines_by_ext[ext]`` als de extensie daar staat.
    - Anders ``default_max_lines`` (400) voor onbekende extensies.
    - In ``exemptions`` of op de ``worklist``: geen check.

    Bij violation: splits de file. De backstop is een hard plafond, geen
    ophoogbaar getal; de worklist is bevroren legacy die alleen krimpt. Zie
    ``SIZE_VIOLATION_HELP`` en ADR-0007.
    """

    def test_no_file_exceeds_size_budget(self) -> None:
        data = load_baseline()
        violations = check_size_violations(
            PROJECT_ROOT,
            set(data["exemptions"]) | set(data["worklist"]),
            data["default_max_lines"],
            data["default_max_lines_by_ext"],
        )

        if violations:
            self.fail(SIZE_VIOLATION_HELP + "\n\n" + "\n".join(violations))

    def test_baseline_json_is_parseable(self) -> None:
        """Sanity check: baseline file bestaat, is valid JSON en heeft structuur."""
        self.assertTrue(BASELINE_PATH.exists(), f"Baseline ontbreekt: {BASELINE_PATH}")
        data = load_baseline()
        self.assertIn("worklist", data)
        self.assertIn("exemptions", data)
        self.assertIn("default_max_lines", data)
        self.assertIn("default_max_lines_by_ext", data)
        self.assertIsInstance(data["worklist"], list)
        self.assertIsInstance(data["exemptions"], list)
        self.assertIsInstance(data["default_max_lines"], int)
        self.assertIsInstance(data["default_max_lines_by_ext"], dict)


class FileSizeSelfTest(TestCase):
    """Test-of-test: verifieer dat de size-check logica zelf werkt.

    Per Tier 1.4 aandachtspunt: architecture tests moeten zelf getest
    zijn, anders kan een stille bug in de check alle violations missen.
    Deze tests roepen ``check_size_violations`` aan tegen een gecontroleerde
    tmp directory met bekende files.
    """

    def test_self_detects_default_violation(self) -> None:
        """File >400 regels zonder per-ext default triggert een violation."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "big.py").write_text("x = 1\n" * 500)
            (root / "small.py").write_text("x = 1\n" * 100)

            violations = check_size_violations(
                root,
                exemptions=set(),
                default_max=400,
            )

            self.assertEqual(len(violations), 1)
            self.assertIn("big.py", violations[0])
            self.assertIn("500", violations[0])
            self.assertIn("default 400", violations[0])

    def test_self_skips_exemptions(self) -> None:
        """Exempt file wordt niet gecheckt, ongeacht grootte."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "huge.py").write_text("x = 1\n" * 5000)

            violations = check_size_violations(
                root,
                exemptions={"huge.py"},
                default_max=400,
            )

            self.assertEqual(violations, [])

    def test_self_skips_excluded_dirs(self) -> None:
        """Files in .venv, migrations, __pycache__ worden niet gescand."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for excluded_dir in (".venv", "migrations", "__pycache__"):
                (root / excluded_dir).mkdir()
                (root / excluded_dir / "big.py").write_text("x = 1\n" * 5000)

            violations = check_size_violations(
                root,
                exemptions=set(),
                default_max=400,
            )

            self.assertEqual(violations, [])

    def test_self_file_at_exact_budget_passes(self) -> None:
        """Een file met precies default_max regels is nog OK (<=)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "edge.py").write_text("x = 1\n" * 400)

            violations = check_size_violations(
                root,
                exemptions=set(),
                default_max=400,
            )

            self.assertEqual(violations, [])

    def test_self_one_over_budget_fails(self) -> None:
        """Een file met 401 regels triggert een violation (strikt >)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "just_over.py").write_text("x = 1\n" * 401)

            violations = check_size_violations(
                root,
                exemptions=set(),
                default_max=400,
            )

            self.assertEqual(len(violations), 1)

    def test_self_css_uses_per_ext_default(self) -> None:
        """Een .css file boven CSS-default (600) faalt met 'default 600'."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "big.css").write_text("/* x */\n" * 700)

            violations = check_size_violations(
                root,
                exemptions=set(),
                default_max=400,
                default_max_by_ext={".py": 400, ".html": 500, ".css": 600, ".js": 500},
            )

            self.assertEqual(len(violations), 1)
            self.assertIn("big.css", violations[0])
            self.assertIn("700", violations[0])
            self.assertIn("default 600", violations[0])

    def test_self_html_under_per_ext_default_passes(self) -> None:
        """Een .html file van 499r blijft onder de HTML-default (500) en passeert."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "page.html").write_text("<p></p>\n" * 499)

            violations = check_size_violations(
                root,
                exemptions=set(),
                default_max=400,
                default_max_by_ext={".py": 400, ".html": 500, ".css": 600, ".js": 500},
            )

            self.assertEqual(violations, [])


def _templates_met_zichtbare_comment(root: Path) -> list[str]:
    """Templates waar een {# #}-comment als tekst in de pagina belandt.

    Django's lexer matcht ``{#.*?#}`` zonder DOTALL, dus een comment die over
    meer dan een regel loopt wordt niet als comment herkend en gewoon
    uitgeschreven. De bezoeker leest hem dan in het scherm. Overkomen op prod
    (31 aug 2026): vier plekken, waaronder de betaalkeuze in de modal "Maak een
    vaste afspraak" en de pagina na een mislukte betaling.
    """
    import re as _re

    tag_re = _re.compile(r"({%.*?%}|{{.*?}}|{#.*?#})")
    overslaan = {".git", "node_modules", ".venv", "staticfiles", "__pycache__"}
    gevonden: list[str] = []
    for pad in sorted(root.rglob("*.html")):
        if any(deel in overslaan for deel in pad.parts):
            continue
        try:
            inhoud = pad.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        rest = tag_re.sub("", inhoud)
        for nummer, regel in enumerate(rest.splitlines(), 1):
            if "{#" in regel or "#}" in regel:
                gevonden.append(f"{pad.relative_to(root)}:{nummer}: {regel.strip()[:70]}")
                break
    return gevonden


class TemplateCommentTests(TestCase):
    """Een template-comment hoort niet zichtbaar te zijn voor de bezoeker."""

    def test_geen_comment_lekt_in_de_pagina(self) -> None:
        lekken = _templates_met_zichtbare_comment(PROJECT_ROOT)
        if lekken:
            self.fail(
                "Template-comment belandt zichtbaar in de pagina:\n"
                "{# #} mag maar een regel beslaan. Loopt de comment over meer "
                "regels, gebruik dan {% comment %} ... {% endcomment %}.\n\n" + "\n".join(lekken)
            )


class TemplateCommentSelfTest(TestCase):
    """Test-of-test: vangt de check een echt meerregelig comment?"""

    def test_meerregelige_comment_wordt_gevonden(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "stuk.html").write_text("{# eerste regel\n   tweede regel #}\n<p>x</p>\n")
            self.assertEqual(len(_templates_met_zichtbare_comment(root)), 1)

    def test_comment_op_een_regel_is_prima(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "goed.html").write_text("{# een regel #}\n<p>x</p>\n")
            self.assertEqual(_templates_met_zichtbare_comment(root), [])


class DRFPermissionClassesTests(TestCase):
    """Elke DRF view class heeft een expliciete ``permission_classes``.

    Rationale: CLAUDE.md sectie "API endpoints: expliciete permissions".
    Geen global ``DEFAULT_PERMISSION_CLASSES`` (dat zou publieke shop
    API's breken of juist open zetten). Publieke endpoints krijgen
    ``AllowAny`` + ``@ratelimit``, authenticated endpoints krijgen
    ``IsAuthenticated``.
    """

    def test_no_drf_view_lacks_permission_classes(self) -> None:
        violations = find_drf_permission_violations(PROJECT_ROOT)
        if violations:
            msg = (
                "DRF view classes zonder expliciete permission_classes:\n"
                "Elke class die van APIView, ViewSet, ModelViewSet of een "
                "vergelijkbare DRF base erft MOET een class-level "
                "permission_classes hebben. Zie CLAUDE.md 'API endpoints: "
                "expliciete permissions' en ADR-0002.\n\n" + "\n".join(violations)
            )
            self.fail(msg)


class DRFPermissionSelfTest(TestCase):
    """Test-of-test voor de DRF permission check.

    Valideert dat de check correct werkt tegen gecontroleerde tmp files
    met bekende violations. Dit voorkomt dat een stille bug in de AST
    parser alle violations onzichtbaar maakt.
    """

    def test_self_drf_without_permissions_detected(self) -> None:
        """Class die van ListAPIView erft zonder permission_classes triggert."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bad.py").write_text(
                "from rest_framework.generics import ListAPIView\n"
                "class MyView(ListAPIView):\n"
                "    serializer_class = None\n"
            )

            violations = find_drf_permission_violations(root)

            self.assertEqual(len(violations), 1)
            self.assertIn("MyView", violations[0])
            self.assertIn("bad.py", violations[0])

    def test_self_drf_with_permissions_passes(self) -> None:
        """Class met class-level permission_classes triggert niet."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "good.py").write_text(
                "from rest_framework.generics import ListAPIView\n"
                "class MyView(ListAPIView):\n"
                "    permission_classes = [object]\n"
            )

            violations = find_drf_permission_violations(root)

            self.assertEqual(violations, [])

    def test_self_drf_annotated_assignment_passes(self) -> None:
        """Class met annotated permission_classes triggert niet."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "annotated.py").write_text(
                "from rest_framework.views import APIView\n"
                "class MyView(APIView):\n"
                "    permission_classes: list = [object]\n"
            )

            violations = find_drf_permission_violations(root)

            self.assertEqual(violations, [])

    def test_self_attribute_base_detected(self) -> None:
        """Class die van ``generics.ListAPIView`` erft wordt herkend als DRF view."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "dotted.py").write_text(
                "from rest_framework import generics\n"
                "class MyView(generics.ListAPIView):\n"
                "    serializer_class = None\n"
            )

            violations = find_drf_permission_violations(root)

            self.assertEqual(len(violations), 1)
            self.assertIn("MyView", violations[0])

    def test_self_non_drf_class_ignored(self) -> None:
        """Gewone class (niet DRF) wordt genegeerd."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "regular.py").write_text(
                "class JustAClass:\n    def hello(self) -> str:\n        return 'world'\n"
            )

            violations = find_drf_permission_violations(root)

            self.assertEqual(violations, [])

    def test_self_syntax_error_file_skipped(self) -> None:
        """File met syntax error wordt overgeslagen, niet als violation geteld."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "broken.py").write_text("def broken(:\n")

            violations = find_drf_permission_violations(root)

            self.assertEqual(violations, [])

    def test_self_permission_classes_in_method_not_counted(self) -> None:
        """Een variabele permission_classes binnen een method telt niet als class-level."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "method_var.py").write_text(
                "from rest_framework.generics import ListAPIView\n"
                "class MyView(ListAPIView):\n"
                "    def get(self, request):\n"
                "        permission_classes = [object]  # niet class-level\n"
                "        return permission_classes\n"
            )

            violations = find_drf_permission_violations(root)

            self.assertEqual(len(violations), 1)
            self.assertIn("MyView", violations[0])


# Customer-facing prijs-modules en het toegestane aantal KALE `resolve_price`-calls.
# 0 = volledig klant-effectieve prijs (moet `resolve_price_for_account` gebruiken).
# De paar uitzonderingen zijn bewust en gedocumenteerd (per-klant korting COMMIT_5).
ACCOUNT_PRICE_MODULES: dict[str, int] = {
    "orders/services/order_create.py": 0,
    "orders/services/order_edit.py": 0,
    "payments/services_modification.py": 0,
    "shop/services/reorder.py": 0,
    "api/serializers/webshop_catalog.py": 0,
    # 1 kale call = de miss-fallback in `_bulk_resolve_prices`, die daarna alsnog
    # via `apply_account_discount` over de hele resolved-dict gekort wordt.
    "shop/views/recurring.py": 1,
    # 2 kale calls = de retail-vergelijking (_get_featured/upsell): toont bewust
    # het volle retail-tarief naast de gekorte huidige prijs.
    "accounts/views/shop_self_service.py": 2,
}


def _count_bare_resolve_price_calls(source: str) -> int:
    """Tel echte `resolve_price(...)`-CALLS via AST (geen docstrings/comments,
    en `resolve_price_for_account` telt NIET mee)."""
    tree = ast.parse(source)
    count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if name == "resolve_price":
                count += 1
    return count


class AccountDiscountBypassTests(TestCase):
    """Vangnet (per-klant korting): customer-facing prijs-modules mogen de
    korting niet omzeilen met kaal `resolve_price` i.p.v.
    `resolve_price_for_account`. Een nieuwe kale call in een van deze modules
    tilt de telling boven de allowance en faalt deze test.
    """

    def test_no_new_bare_resolve_price_in_customer_facing_modules(self) -> None:
        offenders: list[str] = []
        for rel_path, allowed in ACCOUNT_PRICE_MODULES.items():
            source = (PROJECT_ROOT / rel_path).read_text(encoding="utf-8")
            count = _count_bare_resolve_price_calls(source)
            if count > allowed:
                offenders.append(
                    f"{rel_path}: {count} kale resolve_price-calls (toegestaan {allowed})"
                )
        self.assertEqual(
            offenders,
            [],
            "Customer-facing module gebruikt kaal resolve_price; gebruik "
            "resolve_price_for_account(product, category, account):\n" + "\n".join(offenders),
        )

    def test_scanner_detects_introduced_bare_call(self) -> None:
        """Self-test: de AST-scanner ziet een geintroduceerde kale resolve_price-call."""
        source = (
            "from pricing.services import resolve_price\n"
            "def view(product, cat):\n"
            "    return resolve_price(product, cat)\n"
        )
        self.assertEqual(_count_bare_resolve_price_calls(source), 1)

    def test_scanner_ignores_account_aware_call(self) -> None:
        """resolve_price_for_account telt NIET als kale call (geen false positive)."""
        source = (
            "from pricing.services import resolve_price_for_account\n"
            "def view(product, cat, account):\n"
            "    return resolve_price_for_account(product, cat, account)\n"
        )
        self.assertEqual(_count_bare_resolve_price_calls(source), 0)


class CreateOrderAccountWiringTests(TestCase):
    """Vangnet (per-klant korting, tweede laag): een ``create_order(...)``-call
    met een echte klant moet ``account=account_for_customer(customer)`` meegeven,
    anders valt de korting stilletjes weg (de bug die kassa-afhaal + herhaalorder
    raakte). De synthetische toonbankverkoop (counter-klant) is uitgezonderd;
    bewuste account-loze calls staan in ``CREATE_ORDER_ACCOUNTLESS_ALLOWED``.

    Dit vult de blinde vlek van ``AccountDiscountBypassTests``: die bewaakt de
    prijs-primitive, niet of ``create_order``-callers de account voeden.
    """

    def test_no_create_order_drops_account(self) -> None:
        offenders = find_create_order_without_account(PROJECT_ROOT)
        counts: dict[str, int] = {}
        for offender in offenders:
            module = offender.rsplit(":", 1)[0]
            counts[module] = counts.get(module, 0) + 1
        violations = [
            f"{module}: {n} account-loze create_order-call(s) "
            f"(toegestaan {CREATE_ORDER_ACCOUNTLESS_ALLOWED.get(module, 0)})"
            for module, n in sorted(counts.items())
            if n > CREATE_ORDER_ACCOUNTLESS_ALLOWED.get(module, 0)
        ]
        self.assertEqual(
            violations,
            [],
            "create_order met een echte klant zonder account; geef "
            "account=account_for_customer(customer) mee (zie "
            "features/per-klant-korting.md):\n" + "\n".join(violations),
        )

    def test_self_accountless_real_customer_detected(self) -> None:
        """Self-test: een create_order met echte klant en zonder account triggert."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bad.py").write_text(
                "def f(customer, lines):\n    return create_order(customer=customer, lines=lines)\n"
            )
            offenders = find_create_order_without_account(root)
            self.assertEqual(len(offenders), 1)
            self.assertIn("bad.py", offenders[0])

    def test_self_counter_customer_ignored(self) -> None:
        """Self-test: counter-verkoop (synthetische klant) is geen offender."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "counter.py").write_text(
                "def f(tenant, lines):\n"
                "    return create_order(\n"
                "        customer=get_or_create_counter_customer(tenant), lines=lines\n"
                "    )\n"
            )
            self.assertEqual(find_create_order_without_account(root), [])

    def test_self_override_wrapper_is_guarded_too(self) -> None:
        """Self-test: overstappen op de override-wrapper ontsnapt niet aan de guard.

        De backoffice-nieuwe-order-view roept `create_order_with_capacity_override`
        aan in plaats van `create_order`; zonder deze dekking zou een verdwenen
        `account=` daar stilletjes de per-klant korting slopen.
        """
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "wrapper.py").write_text(
                "def f(customer, lines):\n"
                "    return create_order_with_capacity_override(\n"
                "        allow_override=False, customer=customer, lines=lines\n"
                "    )\n"
            )
            offenders = find_create_order_without_account(root)
            self.assertEqual(len(offenders), 1)
            self.assertIn("wrapper.py", offenders[0])

    def test_self_account_passed_ignored(self) -> None:
        """Self-test: een call die account meegeeft is geen offender."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "good.py").write_text(
                "def f(customer, lines, account):\n"
                "    return create_order(customer=customer, lines=lines, account=account)\n"
            )
            self.assertEqual(find_create_order_without_account(root), [])

    def test_self_test_files_skipped(self) -> None:
        """Self-test: test-bestanden worden overgeslagen (bewust kale orders)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "test_foo.py").write_text(
                "def f(customer, lines):\n    return create_order(customer=customer, lines=lines)\n"
            )
            self.assertEqual(find_create_order_without_account(root), [])


class DeterminismGuardrailTests(TestCase):
    """Vangnet: geen weekdag afgeleid van de live klok in tests.

    Een TestCase die ``timezone.now().weekday()`` / ``date.today().weekday()``
    gebruikt is weekdag- en middernacht-afhankelijk (de bewezen flaky-shape uit
    het flaky-tests-traject). Gebruik ``FrozenTimeMixin`` of mock de tijd.
    Bekende legacy staat op de shrink-only ``tests/determinism_allowlist.json``.
    Logica in ``architecture_checks.py``; zie CONTRIBUTING "### Tests".
    """

    def test_no_new_weekday_dependent_clock_in_tests(self) -> None:
        violations = find_weekday_dependent_clock_in_tests(
            PROJECT_ROOT, load_determinism_allowlist()
        )
        if violations:
            self.fail(
                "Weekdag afgeleid van de live klok in test(s). Maak deterministisch "
                "met FrozenTimeMixin of een tijd-mock; bestaande legacy hoort op "
                "tests/determinism_allowlist.json (shrink-only):\n\n" + "\n".join(violations)
            )


class DeterminismGuardrailSelfTest(TestCase):
    """Test-of-test: bewijst dat de weekdag-check een overtreder vangt en de
    vrijstellingen (allowlist, freeze-mixin, tijd-mock, vaste datum) respecteert.
    """

    def _violations(self, source: str, allowlist: set[str] | None = None) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests" / "test_sample.py").write_text(source)
            return find_weekday_dependent_clock_in_tests(root, allowlist or set())

    def test_self_detects_weekday_on_now(self) -> None:
        """``timezone.now().weekday()`` in setUp triggert een violation."""
        src = (
            "from django.test import TestCase\n"
            "from django.utils import timezone\n"
            "class Bad(TestCase):\n"
            "    def setUp(self):\n"
            "        self.wd = timezone.now().weekday()\n"
        )
        violations = self._violations(src)
        self.assertEqual(len(violations), 1)
        self.assertIn("tests/test_sample.py:Bad", violations[0])

    def test_self_detects_weekday_on_date_today(self) -> None:
        """``date.today().weekday()`` in een test-methode triggert ook."""
        src = (
            "from datetime import date\n"
            "from django.test import TestCase\n"
            "class Bad(TestCase):\n"
            "    def test_x(self):\n"
            "        wd = date.today().weekday()\n"
        )
        self.assertEqual(len(self._violations(src)), 1)

    def test_self_respects_allowlist(self) -> None:
        """Een offender op de allowlist levert geen violation."""
        src = (
            "from django.test import TestCase\n"
            "from django.utils import timezone\n"
            "class Bad(TestCase):\n"
            "    def setUp(self):\n"
            "        self.wd = timezone.now().weekday()\n"
        )
        self.assertEqual(self._violations(src, {"tests/test_sample.py:Bad"}), [])

    def test_self_skips_freeze_mixin_class(self) -> None:
        """Een klasse die van FrozenTimeMixin erft is vrijgesteld."""
        src = (
            "from django.test import TestCase\n"
            "from django.utils import timezone\n"
            "class Ok(FrozenTimeMixin, TestCase):\n"
            "    def setUp(self):\n"
            "        self.wd = timezone.now().weekday()\n"
        )
        self.assertEqual(self._violations(src), [])

    def test_self_skips_time_patched_method(self) -> None:
        """Een methode met @patch op een tijdbron wordt overgeslagen."""
        src = (
            "from unittest.mock import patch\n"
            "from django.test import TestCase\n"
            "from django.utils import timezone\n"
            "class Ok(TestCase):\n"
            '    @patch("django.utils.timezone.now")\n'
            "    def test_x(self, m):\n"
            "        wd = timezone.now().weekday()\n"
        )
        self.assertEqual(self._violations(src), [])

    def test_self_ignores_plain_now_without_weekday(self) -> None:
        """Kaal ``timezone.now()`` zonder .weekday() is geen violation (hoog-signaal)."""
        src = (
            "from django.test import TestCase\n"
            "from django.utils import timezone\n"
            "class Ok(TestCase):\n"
            "    def setUp(self):\n"
            "        self.t = timezone.now()\n"
        )
        self.assertEqual(self._violations(src), [])

    def test_self_ignores_fixed_date_constructor(self) -> None:
        """``date(2026, 5, 6).weekday()`` is een vaste datum, geen violation."""
        src = (
            "from datetime import date\n"
            "from django.test import TestCase\n"
            "class Ok(TestCase):\n"
            "    def setUp(self):\n"
            "        self.wd = date(2026, 5, 6).weekday()\n"
        )
        self.assertEqual(self._violations(src), [])


class SkillThinDriftBewakerTests(TestCase):
    """De drift-bewaker dwingt de single-source-werkwijze af.

    Skills met werkwijze-protocol verwijzen naar de canonieke bron
    (``docs/werkwijze/``, ``CLAUDE.md`` of ``docs/WERKWIJZE.md``) en die
    verwijzing is niet dood. Dit is het systeem-afgedwongen vangnet dat
    voorkomt dat een skill stilletjes protocol terug-dupliceert i.p.v. ernaar
    te verwijzen. Zie ``scripts/check_skill_thin.sh`` en
    ``docs/plans/PLAN_WERKWIJZE_BORGING_PORTABILITY.md`` (SLIM 1).
    """

    def test_skills_verwijzen_naar_canonieke_werkwijze(self) -> None:
        script = PROJECT_ROOT / "scripts" / "check_skill_thin.sh"
        if not (PROJECT_ROOT / ".claude" / "skills").is_dir():
            self.skipTest("intern werkproces (skills) zit niet in deze checkout")
        self.assertTrue(script.exists(), f"drift-bewaker ontbreekt: {script}")
        result = subprocess.run(  # noqa: S603 - hardcoded scriptpad, geen user input
            ["bash", str(script)],  # noqa: S607
            capture_output=True,
            text=True,
            cwd=str(PROJECT_ROOT),
            check=False,
        )
        self.assertEqual(
            result.returncode,
            0,
            "scripts/check_skill_thin.sh faalde - een skill dupliceert protocol "
            "zonder canonieke verwijzing, of heeft een dode docs/werkwijze/-verwijzing:\n"
            f"{result.stdout}\n{result.stderr}",
        )


class PrePushConfirmHookTests(TestCase):
    """De pre-push confirm-hook is fail-closed zonder controlling terminal.

    De rode regel "pushen gaat handmatig, met bevestiging" mag niet omzeild
    kunnen worden door een agent, CI of niet-interactieve sessie: zonder tty
    blokkeert de hook (exit != 0). Het interactieve y-pad (mens met terminal)
    is handmatig geverifieerd. Zie ``.githooks/pre-push`` en
    ``docs/plans/PLAN_WERKWIJZE_BORGING_PORTABILITY.md`` (SLIM 2).
    """

    def test_pre_push_blokkeert_zonder_tty(self) -> None:
        hook = PROJECT_ROOT / ".githooks" / "pre-push"
        if not (PROJECT_ROOT / "deploy" / "madeflow.mk").is_file():
            self.skipTest("interne push- en deployroute zit niet in deze checkout")
        self.assertTrue(hook.exists(), f"pre-push hook ontbreekt: {hook}")
        # start_new_session=True koppelt de controlling terminal los (setsid),
        # zodat /dev/tty niet te openen is - precies de agent/CI-situatie.
        result = subprocess.run(  # noqa: S603 - hardcoded hookpad, geen user input
            ["bash", str(hook)],  # noqa: S607
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            cwd=str(PROJECT_ROOT),
            start_new_session=True,
            check=False,
        )
        self.assertNotEqual(
            result.returncode,
            0,
            "pre-push hook liet een push door zonder controlling terminal "
            f"(moet fail-closed zijn):\n{result.stdout}\n{result.stderr}",
        )


class CronRegistryMatchesCrontabTests(TestCase):
    """Wat het architectuur-dashboard belooft, moet ook echt in de crontab staan.

    ``platform_admin/architecture_cron.py`` toont de operator welke cron-jobs
    draaien. Die lijst is losse data, dus hij kan uit de pas lopen met
    ``scripts/crontab`` zonder dat iets het meldt. Precies dat gebeurde met
    ``check_pending_payments``: de registry beloofde "elke 15 min", de crontab
    had de regel nooit gekregen, en het vangnet voor een gemiste Mollie-webhook
    draaide dus nergens (ontdekt 26-07-2026 op de KRS-koppelingcheck).

    Eenrichtingsverkeer: elke registry-entry moet in de crontab staan. Andersom
    niet - de registry is bewust een leesbare selectie, geen volledige spiegel.
    """

    @vereist_app("platform_admin")
    def test_every_registry_job_is_scheduled(self) -> None:
        from platform_admin.architecture_cron import CRON_JOBS

        crontab_path = PROJECT_ROOT / "scripts" / "crontab"
        self.assertTrue(crontab_path.exists(), f"crontab ontbreekt: {crontab_path}")
        actief = [
            regel
            for regel in crontab_path.read_text().splitlines()
            if regel.strip() and not regel.strip().startswith("#")
        ]
        gepland = "\n".join(actief)

        ontbreekt = [job["name"] for job in CRON_JOBS if job["name"] not in gepland]

        self.assertEqual(
            ontbreekt,
            [],
            "Deze jobs staan in het architectuur-dashboard maar draaien nergens: "
            f"{ontbreekt}. Voeg ze toe aan scripts/crontab of haal ze uit CRON_JOBS.",
        )

    @vereist_app("platform_admin")
    def test_registry_schedule_matches_the_crontab_line(self) -> None:
        from platform_admin.architecture_cron import CRON_JOBS

        crontab_path = PROJECT_ROOT / "scripts" / "crontab"
        regels = [
            regel.strip()
            for regel in crontab_path.read_text().splitlines()
            if regel.strip() and not regel.strip().startswith("#")
        ]

        afwijkend: list[str] = []
        for job in CRON_JOBS:
            for regel in regels:
                if job["name"] in regel:
                    if not regel.startswith(job["schedule"] + " "):
                        afwijkend.append(
                            f"{job['name']}: registry={job['schedule']} crontab={regel}"
                        )
                    break

        self.assertEqual(
            afwijkend,
            [],
            f"Registry-schema wijkt af van de crontab-regel: {afwijkend}",
        )
