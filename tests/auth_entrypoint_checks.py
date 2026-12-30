"""Helpers voor de auth-ingangen-guardrail (``tests/test_auth_entrypoints.py``).

Achtergrond: het red-team van 19 aug 2026 (``docs/audit/REDTEAM_2026-08-19.md``)
vond drie gaten met dezelfde vorm: een plek waar een sessie ontstaat of een
auth-pad binnenkomt (gast-account-aanmaak R1, ``/admin/login/`` R2, DRF
Basic-Auth R6) die buiten de gates viel die de "hoofdingang" wel heeft (axes,
ratelimit, 2FA, tenant-binding). Deze module levert de pure bouwstenen om dat
structureel te bewaken:

- ``find_session_login_calls``: AST-walker die elke aanroep van Django's
  ``login()``/``authenticate()`` in productiecode vindt. Elke treffer moet in de
  registry ``tests/auth_entrypoints.json`` staan (discovery-laag).
- ``gates_of``: kijkt door de decorator-keten (``__wrapped__``) van een view en
  zegt welke gates er echt omheen zitten (``axes``, ``ratelimit``,
  ``login_required``, ``role_required``). Werkt op functies, ``as_view()``-views
  en DRF-views. Dit is de behavioural laag: niet "staat er een decorator in de
  bron" maar "zit hij in de keten die Django aanroept".
- ``iter_url_views``: plat overzicht (pad, callable) van een urlconf.
- ``is_auth_required``: of een view auth/rol eist (voor de 2FA-exempt-check).
- ``find_signing_violations``: elk ``signing.loads`` met ``max_age``, elk
  ``signing.dumps`` met ``salt=`` of een ``"scope"``-sleutel in de payload.
- ``find_drf_auth_class_violations``: geen ``BasicAuthentication``/
  ``TokenAuthentication`` in productiecode.

Puur en zonder Django-state waar het kan, zodat de zelftests in tempdirs kunnen
draaien (zelfde stijl als ``tests/architecture_checks.py``).
"""

from __future__ import annotations

import ast
import json
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any, TypedDict

from tests.architecture_checks import PROJECT_ROOT, iter_python_files

REGISTRY_PATH = PROJECT_ROOT / "tests" / "auth_entrypoints.json"

# Code-objecten van de bekende gate-decorators: (bestandsnaam-suffix, functienaam
# of qualname). ``functools.wraps`` kopieert ``__module__``/``__name__`` van de
# gewrapte view, dus het code-object is het enige dat de wrapper nog verraadt.
# Qualname waar de naam alleen niet uniek is (``core/mixins.py`` heeft twee
# ``wrapper``-functies: role_required en tenant_required).
_GATE_SIGNATURES: dict[str, tuple[str, str]] = {
    "axes": ("axes/decorators.py", "inner"),
    "ratelimit": ("django_ratelimit/decorators.py", "_wrapped"),
    "login_required": ("django/contrib/auth/decorators.py", "_view_wrapper"),
    "role_required": ("core/mixins.py", "role_required.<locals>.decorator.<locals>.wrapper"),
}

# Superuser-only decorators (lokaal per app, bewust niet gedeeld): tellen voor de
# backoffice-rolcheck als even streng als ``role_required``.
_SUPERUSER_SIGNATURES: tuple[tuple[str, str], ...] = (
    ("platform_admin/views.py", "superuser_required.<locals>.wrapper"),
    ("core/views_styleguide.py", "superuser_required.<locals>.wrapper"),
    ("payments/views.py", "_superuser_required.<locals>.wrapper"),
)

# Class-based mixins die auth/rol afdwingen (via MRO herkenbaar).
_AUTH_MIXIN_NAMES = frozenset(
    {
        "LoginRequiredMixin",
        "BackofficeLoginRequiredMixin",
        "RoleRequiredMixin",
        "UserPassesTestMixin",
        "PermissionRequiredMixin",
    }
)

_FORBIDDEN_DRF_AUTH = frozenset({"BasicAuthentication", "TokenAuthentication"})


class EntryPoint(TypedDict, total=False):
    """Eén regel uit ``tests/auth_entrypoints.json``."""

    id: str
    qualnames: list[str]
    urlconf: str
    path: str
    gates: list[str]
    kind: str
    reason: str


class DrfAuthException(TypedDict, total=False):
    """Expliciet begrensde uitzondering op de session-only DRF-regel."""

    id: str
    urlconf: str
    path: str
    authentication_classes: list[str]
    methods: list[str]
    reason: str


def load_registry(path: Path = REGISTRY_PATH) -> list[EntryPoint]:
    """Lees de registry; ontbreekt het bestand dan is de lijst leeg (fail-closed)."""
    if not path.exists():
        return []
    data: list[EntryPoint] = json.loads(path.read_text(encoding="utf-8"))["entrypoints"]
    return data


def load_drf_auth_exceptions(path: Path = REGISTRY_PATH) -> list[DrfAuthException]:
    """Lees custom DRF-authuitzonderingen; een ontbrekende sectie is geldig."""
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    data: list[DrfAuthException] = raw.get("drf_auth_exceptions", [])
    return data


# ---------------------------------------------------------------------------
# Discovery: waar ontstaat een sessie?
# ---------------------------------------------------------------------------


def _auth_import_names(tree: ast.Module) -> set[str]:
    """Lokale namen waaronder ``django.contrib.auth.login/authenticate`` bekend zijn."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "django.contrib.auth":
            for alias in node.names:
                if alias.name in {"login", "authenticate"}:
                    names.add(alias.asname or alias.name)
    return names


def _is_session_login_call(node: ast.Call, local_names: set[str]) -> bool:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id in local_names
    if isinstance(func, ast.Attribute) and func.attr in {"login", "authenticate"}:
        # ``auth.login(...)`` met ``from django.contrib import auth``; ``django_otp.login``
        # is de tweede factor en bewust geen sessie-ingang.
        return isinstance(func.value, ast.Name) and func.value.id == "auth"
    return False


def _enclosing_qualnames(tree: ast.Module) -> dict[int, str]:
    """Map van regelnummer -> qualname van de omsluitende functie/methode."""
    result: dict[int, str] = {}

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                visit(child, f"{prefix}{child.name}.")
            elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                qual = f"{prefix}{child.name}"
                for sub in ast.walk(child):
                    if hasattr(sub, "lineno"):
                        result.setdefault(sub.lineno, qual)
                visit(child, f"{qual}.")
            else:
                visit(child, prefix)

    visit(tree, "")
    return result


def _module_qualname(root: Path, path: Path) -> str:
    return ".".join(path.relative_to(root).with_suffix("").parts)


def _is_test_file(path: Path) -> bool:
    name = path.name
    return (
        name.startswith("test_")
        or name.startswith("tests_")
        or name == "tests.py"
        or "tests" in path.parts
        or "tests-browser" in path.parts
    )


def find_session_login_calls(root: Path) -> list[str]:
    """Alle ``<module>.<qualname>`` die Django's ``login()``/``authenticate()`` aanroepen.

    Tests en migraties tellen niet mee. De uitkomst is de "werkelijkheid" die de
    registry moet dekken: een nieuwe aanroep zonder registry-regel = rode test.
    """
    found: list[str] = []
    for path in iter_python_files(root):
        if _is_test_file(path) or "migrations" in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        local_names = _auth_import_names(tree)
        has_auth_alias = any(
            isinstance(n, ast.ImportFrom)
            and n.module == "django.contrib"
            and any(a.name == "auth" for a in n.names)
            for n in ast.walk(tree)
        )
        if not local_names and not has_auth_alias:
            continue
        quals = _enclosing_qualnames(tree)
        module = _module_qualname(root, path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _is_session_login_call(node, local_names):
                qual = quals.get(node.lineno, "<module>")
                entry = f"{module}.{qual}"
                if entry not in found:
                    found.append(entry)
    return found


# ---------------------------------------------------------------------------
# Gates: wat zit er echt om een view heen?
# ---------------------------------------------------------------------------


def _code_signature(fn: Any) -> tuple[str, str, str] | None:
    code = getattr(fn, "__code__", None)
    if code is None:
        return None
    return (code.co_filename.replace("\\", "/"), code.co_name, code.co_qualname)


def _unwrap_chain(view: Any) -> Iterator[Any]:
    """Loop de ``__wrapped__``-keten af, ook door bound methods en as_view-views."""
    seen: set[int] = set()
    current = view
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        if hasattr(current, "__func__"):  # bound method
            current = current.__func__
            continue
        current = getattr(current, "__wrapped__", None)


def gates_of(view: Callable[..., Any]) -> set[str]:
    """Gate-namen die aantoonbaar in de decorator-keten van ``view`` zitten.

    Kijkt naar het code-object van elke wrapper (``functools.wraps`` verbergt
    module en naam, maar niet ``__code__``). Voor class-based views telt ook
    de MRO van ``view.view_class`` (LoginRequiredMixin c.s. -> ``login_required``,
    RoleRequiredMixin -> ``role_required``).
    """
    gates: set[str] = set()
    for fn in _unwrap_chain(view):
        sig = _code_signature(fn)
        if sig is not None:
            filename, name, qualname = sig
            for gate, (suffix, wrapper_name) in _GATE_SIGNATURES.items():
                if filename.endswith(suffix) and wrapper_name in (name, qualname):
                    gates.add(gate)
            for suffix, wrapper_qualname in _SUPERUSER_SIGNATURES:
                if filename.endswith(suffix) and qualname == wrapper_qualname:
                    gates.add("superuser_required")
    view_class = getattr(view, "view_class", None)
    if view_class is not None:
        mro_names = {klass.__name__ for klass in view_class.__mro__}
        if mro_names & _AUTH_MIXIN_NAMES:
            gates.add("login_required")
        if "RoleRequiredMixin" in mro_names or "BackofficeLoginRequiredMixin" in mro_names:
            gates.add("role_required")
    return gates


# ---------------------------------------------------------------------------
# URL-overzicht en auth-detectie (voor de 2FA-exempt-check)
# ---------------------------------------------------------------------------


def iter_url_views(urlconf: str) -> Iterator[tuple[str, Callable[..., Any]]]:
    """Plat (pad, view) over alle (geneste) patterns van een urlconf."""
    from django.urls import URLPattern, URLResolver, get_resolver

    def walk(patterns: list[Any], prefix: str) -> Iterator[tuple[str, Callable[..., Any]]]:
        for entry in patterns:
            if isinstance(entry, URLResolver):
                yield from walk(entry.url_patterns, prefix + str(entry.pattern))
            elif isinstance(entry, URLPattern):
                yield prefix + str(entry.pattern), entry.callback

    yield from walk(get_resolver(urlconf).url_patterns, "/")


def is_auth_required(view: Callable[..., Any]) -> bool:
    """True als de view auth of een rol eist (decorator, mixin of DRF-permission).

    Fail-closed-interpretatie voor DRF: alleen een expliciet ``AllowAny``
    (of lege lijst) telt als publiek.
    """
    gates = gates_of(view)
    if gates & {"login_required", "role_required"}:
        return True
    cls = getattr(view, "cls", None) or getattr(view, "view_class", None)
    permission_classes = getattr(cls, "permission_classes", None)
    if permission_classes is None:
        return False
    names = {getattr(p, "__name__", str(p)) for p in permission_classes}
    return bool(names) and names != {"AllowAny"}


def find_login_only_function_views(urlconf: str) -> list[str]:
    """Paden van function-based views met ``login_required`` maar zonder rolcheck.

    Op een backoffice-host is ingelogd zijn niet genoeg: de ``User`` is globaal,
    dus ook een webshopklant of medewerker van een andere bakkerij is ingelogd.
    Een view moet daarom ook ``role_required`` of een superuser-decorator dragen
    (BakteamROOD okt 2026, BTR-2026-0022). Class-based en DRF-views vallen buiten
    deze check (eigen mixin- en permission-guards).
    """
    found: list[str] = []
    for path, view in iter_url_views(urlconf):
        if getattr(view, "view_class", None) is not None or getattr(view, "cls", None) is not None:
            continue
        gates = gates_of(view)
        if "login_required" in gates and not gates & {"role_required", "superuser_required"}:
            found.append(path)
    return found


# ---------------------------------------------------------------------------
# Begrensde uitzonderingen op session-only DRF
# ---------------------------------------------------------------------------


def _qualified_name(value: type[Any]) -> str:
    return f"{value.__module__}.{value.__qualname__}"


def custom_drf_auth_classes(view: Callable[..., Any]) -> tuple[str, ...]:
    """Niet-sessie-authenticators die een DRF-view werkelijk gebruikt."""
    from rest_framework.authentication import SessionAuthentication
    from rest_framework.views import APIView

    view_class = getattr(view, "cls", None) or getattr(view, "view_class", None)
    if not isinstance(view_class, type) or not issubclass(view_class, APIView):
        return ()
    classes = getattr(view_class, "authentication_classes", ())
    return tuple(
        sorted(
            _qualified_name(authenticator)
            for authenticator in classes
            if isinstance(authenticator, type)
            and not issubclass(authenticator, SessionAuthentication)
        )
    )


def drf_view_methods(view: Callable[..., Any]) -> tuple[str, ...]:
    """Publieke businessmethodes van een DRF-view, zonder HEAD/OPTIONS."""
    view_class = getattr(view, "cls", None) or getattr(view, "view_class", None)
    if not isinstance(view_class, type):
        return ()
    method_names = ("get", "post", "put", "patch", "delete")
    return tuple(name.upper() for name in method_names if callable(getattr(view_class, name, None)))


def find_drf_auth_exception_violations(
    routes: Iterable[tuple[str, str, Callable[..., Any]]],
    exceptions: list[DrfAuthException],
) -> list[str]:
    """Vergelijk alle custom-authroutes exact met hun registry-uitzondering."""
    violations: list[str] = []
    registered: dict[tuple[str, str], DrfAuthException] = {}
    for entry in exceptions:
        key = (entry.get("urlconf", ""), entry.get("path", ""))
        if not all(entry.get(field) for field in ("id", "urlconf", "path", "reason")):
            violations.append(f"ongeldige drf_auth_exception: {entry!r}")
            continue
        if key in registered:
            violations.append(f"dubbele drf_auth_exception: {key[0]} {key[1]}")
            continue
        registered[key] = entry

    discovered: set[tuple[str, str]] = set()
    for urlconf, path, view in routes:
        actual_auth = custom_drf_auth_classes(view)
        if not actual_auth:
            continue
        key = (urlconf, path)
        discovered.add(key)
        matched_entry = registered.get(key)
        if matched_entry is None:
            violations.append(f"custom DRF-auth zonder uitzondering: {urlconf} {path}")
            continue
        expected_auth = tuple(sorted(matched_entry.get("authentication_classes", [])))
        expected_methods = tuple(
            sorted(method.upper() for method in matched_entry.get("methods", []))
        )
        actual_methods = tuple(sorted(drf_view_methods(view)))
        if expected_auth != actual_auth:
            violations.append(
                f"auth mismatch voor {matched_entry['id']}: verwacht {expected_auth}, "
                f"vond {actual_auth}"
            )
        if expected_methods != actual_methods:
            violations.append(
                f"methodemismatch voor {matched_entry['id']}: verwacht {expected_methods}, "
                f"vond {actual_methods}"
            )

    for key, entry in registered.items():
        if key not in discovered:
            violations.append(
                f"geregistreerde custom DRF-auth ontbreekt: {entry['id']} ({key[0]} {key[1]})"
            )
    return violations


# ---------------------------------------------------------------------------
# Token-hygiëne en DRF-auth-klassen (AST)
# ---------------------------------------------------------------------------


def _kwarg_names(call: ast.Call) -> set[str]:
    return {kw.arg for kw in call.keywords if kw.arg}


def _payload_has_scope(call: ast.Call) -> bool:
    if not call.args:
        return False
    payload = call.args[0]
    if not isinstance(payload, ast.Dict):
        return False
    return any(isinstance(k, ast.Constant) and k.value == "scope" for k in payload.keys)


def find_signing_violations(root: Path) -> list[str]:
    """``signing.loads`` zonder ``max_age`` of ``signing.dumps`` zonder scope/salt.

    Een token zonder ``max_age`` verloopt nooit; een token zonder scope of salt
    is herbruikbaar in elke andere consume-view die hetzelfde ``SECRET_KEY``
    gebruikt (token-confusion). ``docs/audit/REDTEAM_2026-08-19.md`` R1/R11.
    """
    violations: list[str] = []
    for path in iter_python_files(root):
        if _is_test_file(path) or "migrations" in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        rel = path.relative_to(root)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if not (isinstance(node.func.value, ast.Name) and node.func.value.id == "signing"):
                continue
            kwargs = _kwarg_names(node)
            if node.func.attr == "loads" and "max_age" not in kwargs:
                violations.append(f"{rel}:{node.lineno} signing.loads zonder max_age")
            if node.func.attr == "dumps" and "salt" not in kwargs and not _payload_has_scope(node):
                violations.append(f"{rel}:{node.lineno} signing.dumps zonder salt= of 'scope'")
    return violations


def find_drf_auth_class_violations(root: Path) -> list[str]:
    """Elke verwijzing naar Basic-/TokenAuthentication in productiecode.

    Sessie-auth is de enige DRF-ingang die door axes en de 2FA-middleware loopt
    (``docs/audit/REDTEAM_2026-08-19.md`` R6).
    """
    violations: list[str] = []
    for path in iter_python_files(root):
        if _is_test_file(path) or "migrations" in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        rel = path.relative_to(root)
        for node in ast.walk(tree):
            name = None
            if isinstance(node, ast.Name):
                name = node.id
            elif isinstance(node, ast.Attribute):
                name = node.attr
            elif isinstance(node, ast.alias):
                name = node.name.rsplit(".", 1)[-1]
            if name in _FORBIDDEN_DRF_AUTH:
                violations.append(f"{rel}:{getattr(node, 'lineno', 0)} {name}")
    return violations
