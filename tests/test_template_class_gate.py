"""Borgt dat de class-gate ``{% extends %}`` volgt en parent-inline-classes erft.

Achtergrond: de auth-pagina's (login, TOTP-enroll/verify) extenden
``auth/_auth_base.html``, dat de gedeelde auth-card-CSS inline draagt. Een class
die alleen in die parent staat mag de child niet ten onrechte blokkeren.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from django.test import SimpleTestCase

_ROOT = Path(__file__).resolve().parent.parent
_HOOK = _ROOT / "scripts" / "check_template_css_classes.py"


def _load_hook() -> object:
    spec = importlib.util.spec_from_file_location("class_gate_under_test", _HOOK)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ClassGateExtendsTests(SimpleTestCase):
    """De gate telt classes uit de {% extends %}-parent als gedefinieerd."""

    def setUp(self) -> None:
        self.gate = _load_hook()

    def test_inherited_defines_pulls_parent_inline_classes(self) -> None:
        child = '{% extends "auth/_auth_base.html" %}\n{% block auth_body %}x{% endblock %}'
        inherited = self.gate._inherited_defines(child)  # type: ignore[attr-defined]
        self.assertIn("login-button", inherited)
        self.assertIn("login-form", inherited)
        self.assertIn("error-list", inherited)

    def test_parent_in_app_templatemap_wordt_gevonden(self) -> None:
        """``kassa/403.html`` staat in ``kassa/templates/``, niet in ``templates/``."""
        child = '{% extends "kassa/403.html" %}\n{% block body %}x{% endblock %}'
        inherited = self.gate._inherited_defines(child)  # type: ignore[attr-defined]
        self.assertIn("k-403-msg", inherited)
        self.assertIn("k-403-logout", inherited)

    def test_no_extends_means_no_inheritance(self) -> None:
        self.assertEqual(
            self.gate._inherited_defines("<div class='x'></div>"),  # type: ignore[attr-defined]
            set(),
        )

    def test_shared_base_children_not_flagged(self) -> None:
        """De echte gedeelde-base-pagina's blokkeren niet meer op parent-classes."""
        for tpl in (
            "templates/auth/login.html",
            "templates/auth/totp_enroll.html",
            "templates/auth/totp_verify.html",
        ):
            self.assertEqual(
                self.gate.missing_for(tpl, set()),  # type: ignore[attr-defined]
                set(),
                msg=f"{tpl} zou geen ontbrekende classes mogen hebben",
            )

    def test_beheerschil_en_receptimport_tegen_pa_css(self) -> None:
        """De neutrale beheerschil en de AI-receptimport worden getoetst, tegen de pa-css."""
        for tpl in (
            "templates/beheer/base.html",
            "templates/recipes/import/start.html",
            "templates/recipes/import/review.html",
        ):
            self.assertEqual(
                self.gate.missing_for(tpl, set()),  # type: ignore[attr-defined]
                set(),
                msg=f"{tpl} gebruikt een class die niet in de pa-css staat",
            )
        verzonnen = self.gate.classes_in_template('<div class="pa-bestaat-niet"></div>')  # type: ignore[attr-defined]
        self.assertIn("pa-bestaat-niet", verzonnen)
