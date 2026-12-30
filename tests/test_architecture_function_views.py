"""Architecture meta-test voor function-based DRF views (``@api_view``).

Spiegel van de class-based check in ``tests/test_architecture.py`` voor
function-based views. Apart bestand zodat ``test_architecture.py`` onder
het 400-regel size-budget blijft (gesplitst per gelijke reden als de
helpers in ``tests/architecture_checks.py``).

Zie ``tests/test_architecture.py`` voor de volledige rationale en de
class-based variant. Zie ``tests/architecture_checks.py`` voor de
``find_drf_function_view_permission_violations`` walker.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from django.test import TestCase

from tests.architecture_checks import (
    PROJECT_ROOT,
    find_drf_function_view_permission_violations,
)


class DRFFunctionViewPermissionTests(TestCase):
    """Elke ``@api_view``-functie heeft een expliciete ``@permission_classes``.

    Spiegel van ``DRFPermissionClassesTests`` voor function-based DRF views.
    Rationale: ADR-0001 verbiedt globale ``DEFAULT_PERMISSION_CLASSES``, dus
    een ``@api_view`` zonder ``@permission_classes`` is impliciet ``AllowAny``.
    Werkt, maar verbergt de intent. Deze test maakt expliciete annotatie
    verplicht voor leesbaarheid.

    Tot 3.2.3 stond hier ``@unittest.skip`` met TODO-referentie. Sinds
    3.2.3 zijn de 4 betrokken endpoints (``health``, ``available_dates``,
    ``checkout_config``, ``order_status_view``) in nieuwe ``api/views/``
    modules met expliciete ``@permission_classes([AllowAny])``. Skip
    daarmee weg.
    """

    def test_no_drf_function_view_lacks_permission_classes(self) -> None:
        violations = find_drf_function_view_permission_violations(PROJECT_ROOT)
        if violations:
            msg = (
                "DRF @api_view-functies zonder expliciete @permission_classes:\n"
                "Elke function-based view die @api_view gebruikt MOET ook "
                "@permission_classes([...]) hebben (AllowAny of [] beide oké). "
                "Zie CLAUDE.md 'API endpoints: expliciete permissions' en "
                "ADR-0001.\n\n" + "\n".join(violations)
            )
            self.fail(msg)


class DRFFunctionViewPermissionSelfTest(TestCase):
    """Test-of-test voor de @api_view permission check.

    Valideert dat de walker correct werkt tegen gecontroleerde tmp files
    met bekende violations. Zonder zelftest kan een stille bug in de AST
    parser alle violations onzichtbaar maken (zelfde risico als bij de
    class-based variant).
    """

    def test_self_function_without_permissions_detected(self) -> None:
        """Function met @api_view maar zonder @permission_classes triggert."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bad.py").write_text(
                "from rest_framework.decorators import api_view\n"
                "@api_view(['GET'])\n"
                "def my_view(request):\n"
                "    return None\n"
            )

            violations = find_drf_function_view_permission_violations(root)

            self.assertEqual(len(violations), 1)
            self.assertIn("my_view", violations[0])
            self.assertIn("bad.py", violations[0])

    def test_self_function_with_permissions_passes(self) -> None:
        """Function met beide decorators triggert niet."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "good.py").write_text(
                "from rest_framework.decorators import api_view, permission_classes\n"
                "from rest_framework.permissions import AllowAny\n"
                "@api_view(['GET'])\n"
                "@permission_classes([AllowAny])\n"
                "def my_view(request):\n"
                "    return None\n"
            )

            violations = find_drf_function_view_permission_violations(root)

            self.assertEqual(violations, [])

    def test_self_regular_function_ignored(self) -> None:
        """Functie zonder @api_view wordt genegeerd, geen false positive."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "regular.py").write_text("def hello() -> str:\n    return 'world'\n")

            violations = find_drf_function_view_permission_violations(root)

            self.assertEqual(violations, [])
