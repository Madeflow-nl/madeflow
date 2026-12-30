"""Architecture-guardrail: elke auth-ingang passeert dezelfde gates.

Waarom: het red-team van 19 aug 2026 (``docs/audit/REDTEAM_2026-08-19.md``)
vond drie gaten met één vorm. De hoofdingang (``/login/``) had axes, 2FA en
tenant-binding; daarnaast stonden zijdeuren die dat niet hadden: account-aanmaak
vanaf de bevestigingspagina (R1), ``/admin/login/`` (R2) en DRF Basic-Auth (R6).
Elk gat is los gedicht, maar zonder bewaking voegt de volgende feature weer een
zijdeur toe zonder dat iemand het merkt.

Wat deze test afdwingt (registry: ``tests/auth_entrypoints.json``):

1. **Discovery**: elke ``login()``/``authenticate()``-aanroep en elke
   LoginView/admin-login-route staat in de registry. Nieuwe ingang zonder
   registry-regel = rood.
2. **Gates**: de gates die de registry claimt zitten aantoonbaar in de
   decorator-keten (``__wrapped__``), en elke niet-middleware-ingang heeft
   minimaal axes of ratelimit.
3. **2FA-exempt**: onder de ``TotpEnforcementMiddleware.EXEMPT_PREFIXES`` staan
   alleen publieke routes, tenzij expliciet allowlisted (de 2FA-pagina's zelf).
4. **DRF**: alleen ``SessionAuthentication``; geen Basic/Token in productiecode.
5. **Tokens**: ``signing.loads`` altijd met ``max_age``; ``signing.dumps`` met
   ``salt=`` of een ``"scope"`` in de payload.

Uitbreiden = een registry-regel mét reden toevoegen, nooit de test verzwakken.
Helpers en zelftests: ``tests/auth_entrypoint_checks.py``.
"""

from __future__ import annotations

import importlib
import json
import tempfile
from pathlib import Path
from typing import Any

from django.conf import settings
from django.contrib.auth.views import LoginView
from django.test import TestCase
from django.urls import resolve
from rest_framework.authentication import BaseAuthentication, SessionAuthentication
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from tests.architecture_checks import PROJECT_ROOT
from tests.auth_entrypoint_checks import (
    DrfAuthException,
    EntryPoint,
    custom_drf_auth_classes,
    find_drf_auth_class_violations,
    find_drf_auth_exception_violations,
    find_session_login_calls,
    find_signing_violations,
    gates_of,
    is_auth_required,
    iter_url_views,
    load_drf_auth_exceptions,
    load_registry,
)

URLCONFS = (
    "bakery_backoffice.urls",
    "shop.urls",
    "kassa.urls",
    "bakery_backoffice.urls_landing",
)
BRUTE_FORCE_GATES = {"axes", "ratelimit"}


def _registered_views(registry: list[EntryPoint]) -> list[tuple[EntryPoint, Any]]:
    out: list[tuple[EntryPoint, Any]] = []
    for entry in registry:
        if "path" in entry:
            out.append((entry, resolve(entry["path"], urlconf=entry["urlconf"]).func))
    return out


def _is_login_route(view: Any) -> bool:
    """LoginView-subklasse of de admin-login: een sessie-ingang zonder expliciete ``login()``."""
    view_class = getattr(view, "view_class", None)
    if view_class is not None and issubclass(view_class, LoginView):
        return True
    target = view
    while getattr(target, "__wrapped__", None) is not None:
        target = target.__wrapped__
    qual = getattr(target, "__qualname__", "")
    return qual.endswith("AdminSite.login")


class AuthEntrypointRegistryTests(TestCase):
    """Discovery-laag: de registry dekt de werkelijkheid."""

    def setUp(self) -> None:
        self.registry = load_registry()
        self.assertTrue(self.registry, "tests/auth_entrypoints.json ontbreekt of is leeg")

    def test_every_login_call_is_registered(self) -> None:
        registered = {q for e in self.registry for q in e.get("qualnames", [])}
        missing = sorted(set(find_session_login_calls(PROJECT_ROOT)) - registered)
        self.assertEqual(
            missing,
            [],
            "Nieuwe login()/authenticate()-aanroep zonder registry-regel. Voeg 'm toe aan "
            "tests/auth_entrypoints.json met gate + reden (axes of ratelimit verplicht):\n  "
            + "\n  ".join(missing),
        )

    def test_every_login_route_is_registered(self) -> None:
        registered_funcs = {id(view) for _entry, view in _registered_views(self.registry)}
        missing: list[str] = []
        for urlconf in URLCONFS:
            for path, view in iter_url_views(urlconf):
                if _is_login_route(view) and id(view) not in registered_funcs:
                    missing.append(f"{urlconf} {path}")
        self.assertEqual(
            missing,
            [],
            "Login-route (LoginView/admin) zonder registry-regel:\n  " + "\n  ".join(missing),
        )

    def test_registered_qualnames_exist(self) -> None:
        for entry in self.registry:
            for qual in entry.get("qualnames", []):
                # Module kan geneste pakketten hebben: probeer van lang naar kort.
                parts = qual.split(".")
                obj: Any = None
                for cut in range(len(parts) - 1, 0, -1):
                    try:
                        obj = importlib.import_module(".".join(parts[:cut]))
                    except ModuleNotFoundError:
                        continue
                    for attr in parts[cut:]:
                        obj = getattr(obj, attr, None)
                        if obj is None:
                            break
                    if obj is not None:
                        break
                self.assertIsNotNone(obj, f"registry-qualname bestaat niet meer: {qual}")


class AuthEntrypointGateTests(TestCase):
    """Gate-laag: wat de registry claimt zit echt in de keten."""

    def setUp(self) -> None:
        self.registry = load_registry()

    def test_claimed_gates_are_in_the_decorator_chain(self) -> None:
        problems: list[str] = []
        for entry, view in _registered_views(self.registry):
            found = gates_of(view)
            claimed = set(entry.get("gates", []))
            if not claimed <= found:
                problems.append(
                    f"{entry['id']}: claimt {sorted(claimed)}, keten heeft {sorted(found)}"
                )
        self.assertEqual(problems, [], "\n".join(problems))

    def test_every_route_entry_has_a_brute_force_gate(self) -> None:
        weak = [
            f"{e['id']} ({e.get('kind')})"
            for e in self.registry
            if e.get("kind") != "middleware" and not (set(e.get("gates", [])) & BRUTE_FORCE_GATES)
        ]
        self.assertEqual(
            weak,
            [],
            "Auth-ingang zonder axes of ratelimit (een wachtwoord of token raden mag nooit "
            "onbeperkt): " + ", ".join(weak),
        )

    def test_every_entry_has_a_reason(self) -> None:
        for entry in self.registry:
            self.assertTrue(entry.get("reason", "").strip(), f"{entry['id']} mist een reden")


class TotpExemptPrefixTests(TestCase):
    """Onder een 2FA-exempt-prefix staan alleen publieke routes (R2, R12)."""

    def test_exempt_prefixes_cover_only_public_routes(self) -> None:
        from accounts.middleware_totp import TotpEnforcementMiddleware

        raw = json.loads(
            (PROJECT_ROOT / "tests" / "auth_entrypoints.json").read_text(encoding="utf-8")
        )
        allow = [a["path_prefix"] for a in raw.get("totp_exempt_allowlist", [])]
        offenders: list[str] = []
        for path, view in iter_url_views("bakery_backoffice.urls"):
            exempt = any(path.startswith(p) for p in TotpEnforcementMiddleware.EXEMPT_PREFIXES)
            if exempt and is_auth_required(view) and not any(path.startswith(a) for a in allow):
                offenders.append(path)
        self.assertEqual(
            offenders,
            [],
            "Route die login/rol eist maar onder een 2FA-exempt-prefix valt (staff zonder "
            "geverifieerde 2FA komt erbij). Versmal de prefix in accounts/middleware_totp.py "
            "of allowlist 'm met reden:\n  " + "\n  ".join(offenders),
        )


class DrfSessionOnlyTests(TestCase):
    """DRF kent maar één ingang: de sessie (R6)."""

    def test_default_authentication_is_session_only(self) -> None:
        classes = settings.REST_FRAMEWORK.get("DEFAULT_AUTHENTICATION_CLASSES")
        self.assertEqual(
            classes,
            ["rest_framework.authentication.SessionAuthentication"],
            "Basic/Token-auth omzeilt axes en de 2FA-middleware.",
        )

    def test_no_basic_or_token_authentication_in_code(self) -> None:
        self.assertEqual(find_drf_auth_class_violations(PROJECT_ROOT), [])

    def test_custom_authentication_routes_match_explicit_exceptions(self) -> None:
        routes = (
            (urlconf, path, view) for urlconf in URLCONFS for path, view in iter_url_views(urlconf)
        )
        self.assertEqual(
            find_drf_auth_exception_violations(routes, load_drf_auth_exceptions()),
            [],
        )


class SigningHygieneTests(TestCase):
    """Signed tokens verlopen en hebben een scope (R1/R11)."""

    def test_no_signing_violations(self) -> None:
        self.assertEqual(find_signing_violations(PROJECT_ROOT), [])


class AuthEntrypointSelfTests(TestCase):
    """Zelftests van de AST-scanners op een tempdir."""

    def _write(self, tmp: Path, rel: str, source: str) -> None:
        target = tmp / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")

    def test_self_detects_login_call_and_skips_tests(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            self._write(
                tmp,
                "app/views.py",
                "from django.contrib.auth import login\n"
                "def sneaky(request):\n    login(request, request.user)\n",
            )
            self._write(
                tmp, "app/tests_views.py", "from django.contrib.auth import login\nlogin(1, 2)\n"
            )
            self.assertEqual(find_session_login_calls(tmp), ["app.views.sneaky"])

    def test_self_detects_auth_alias_call(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            self._write(
                tmp,
                "app/views.py",
                "from django.contrib import auth\n"
                "class V:\n    def post(self, request):\n        auth.login(request, None)\n",
            )
            self.assertEqual(find_session_login_calls(tmp), ["app.views.V.post"])

    def test_self_ignores_otp_login(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            self._write(
                tmp, "app/views.py", "import django_otp\ndef v(r):\n    django_otp.login(r, None)\n"
            )
            self.assertEqual(find_session_login_calls(tmp), [])

    def test_self_signing_rules(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            self._write(
                tmp,
                "app/tokens.py",
                "from django.core import signing\n"
                "a = signing.dumps({'uid': 1})\n"
                "b = signing.dumps({'uid': 1, 'scope': 'x'})\n"
                "c = signing.dumps({'uid': 1}, salt='s')\n"
                "d = signing.loads('t')\n"
                "e = signing.loads('t', max_age=60)\n",
            )
            violations = find_signing_violations(tmp)
            self.assertEqual(len(violations), 2, violations)
            self.assertIn("app/tokens.py:2", violations[0])
            self.assertIn("app/tokens.py:5", violations[1])

    def test_self_drf_auth_rule(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            self._write(
                tmp,
                "app/views.py",
                "from rest_framework.authentication import BasicAuthentication\n"
                "x = [BasicAuthentication]\n",
            )
            self.assertTrue(find_drf_auth_class_violations(tmp))
            self._write(
                tmp,
                "app/views.py",
                "from rest_framework.authentication import SessionAuthentication\n",
            )
            self.assertEqual(find_drf_auth_class_violations(tmp), [])

    def test_self_custom_drf_auth_requires_exact_exception(self) -> None:
        class CustomAuthentication(BaseAuthentication):  # type: ignore[misc]
            pass

        class DeviceView(APIView):  # type: ignore[misc]
            authentication_classes = [CustomAuthentication]
            permission_classes = [AllowAny]

            def get(self, request: Any) -> None:
                return None

        route = ("project.urls", "/api/device/", DeviceView.as_view())
        authenticator = f"{CustomAuthentication.__module__}.{CustomAuthentication.__qualname__}"
        entry: DrfAuthException = {
            "id": "device",
            "urlconf": "project.urls",
            "path": "/api/device/",
            "authentication_classes": [authenticator],
            "methods": ["GET"],
            "reason": "Dedicated device credential.",
        }

        self.assertIn(
            "zonder uitzondering",
            find_drf_auth_exception_violations([route], [])[0],
        )
        self.assertEqual(find_drf_auth_exception_violations([route], [entry]), [])

    def test_self_custom_drf_auth_detects_removed_auth_and_route_widening(self) -> None:
        class CustomAuthentication(BaseAuthentication):  # type: ignore[misc]
            pass

        class DeviceView(APIView):  # type: ignore[misc]
            authentication_classes = [CustomAuthentication]
            permission_classes = [AllowAny]

            def get(self, request: Any) -> None:
                return None

            def post(self, request: Any) -> None:
                return None

        authenticator = f"{CustomAuthentication.__module__}.{CustomAuthentication.__qualname__}"
        entry: DrfAuthException = {
            "id": "device",
            "urlconf": "project.urls",
            "path": "/api/device/",
            "authentication_classes": [authenticator],
            "methods": ["GET"],
            "reason": "Dedicated device credential.",
        }
        widened = ("project.urls", "/api/device/", DeviceView.as_view())

        self.assertIn(
            "methodemismatch",
            find_drf_auth_exception_violations([widened], [entry])[0],
        )

        DeviceView.authentication_classes = [SessionAuthentication]
        self.assertIn(
            "geregistreerde custom DRF-auth ontbreekt",
            find_drf_auth_exception_violations([widened], [entry])[0],
        )

    def test_self_session_auth_subclasses_remain_session_compatible(self) -> None:
        class CsrfExemptSessionAuthentication(SessionAuthentication):  # type: ignore[misc]
            pass

        class SessionView(APIView):  # type: ignore[misc]
            authentication_classes = [CsrfExemptSessionAuthentication]
            permission_classes = [AllowAny]

        self.assertEqual(custom_drf_auth_classes(SessionView.as_view()), ())

    def test_self_gates_of_sees_wrappers(self) -> None:
        from axes.decorators import axes_dispatch
        from django_ratelimit.decorators import ratelimit

        def view(request: Any) -> None:
            return None

        wrapped = ratelimit(key="ip", rate="1/m")(axes_dispatch(view))
        self.assertEqual(gates_of(wrapped), {"axes", "ratelimit"})
        self.assertEqual(gates_of(view), set())
