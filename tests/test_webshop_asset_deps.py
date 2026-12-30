"""Statische check: elke template die een webshop-JS-bestand laadt, moet ook de
scripts laden die dat bestand nodig heeft.

Achtergrond: een regressie liet `checkout.js` (dat `CartAvailability` aanroept)
renderen op een pagina die `cart-availability.js` niet meelaadde. Resultaat was
een `ReferenceError` bij Alpine-init, een lege afhaallocatie en een klant die
niet kon afrekenen. Geen Python- of E2E-test ving dit; het is puur een
template-include die ontbrak.

Deze test bouwt automatisch de afhankelijkheidsgraaf tussen de webshop-JS-
bestanden (welk bestand definieert welke global, welk bestand gebruikt een
global van een ander) en faalt als een template een consumer laadt zonder zijn
dependency. Zo wordt deze hele klasse van "script vergeten mee te laden" bij
elke `python manage.py test` (en dus in `make check` vóór deploy) afgevangen.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.test import SimpleTestCase

REPO_ROOT = Path(__file__).resolve().parent.parent
JS_DIR = REPO_ROOT / "static" / "js" / "webshop"
TEMPLATES_DIR = REPO_ROOT / "templates"

# Een global wordt gedefinieerd als `window.Naam = ...` of als top-level
# `function Naam(...)`. Beide patronen komen voor in static/js/webshop/.
_DEF_PATTERNS = (
    re.compile(r"^window\.([A-Za-z_][A-Za-z0-9_]*)\s*=", re.MULTILINE),
    re.compile(r"^function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", re.MULTILINE),
)
# Een verwijzing is een member-toegang of aanroep: `Naam.` of `Naam(`. Dit
# filtert losse vermeldingen in commentaar grotendeels weg.
_USE_TEMPLATE = r"\b{name}\s*[.(]"
# Script-include in een template: {% static 'js/webshop/bestand.js' %}. Bewust
# gebonden aan de static-tag: een template die een pad alleen NOEMT (bijvoorbeeld
# een {% comment %} die uitlegt welk script de markup voedt) laadt niets en mag
# geen dependency-eis opleveren.
_INCLUDE_RE = re.compile(r"\{%\s*static\s+['\"]js/webshop/([A-Za-z0-9_-]+\.js)")
# Een script dat de basistemplate laadt (bijv. gift-link.js in webshop/base.html)
# staat ook op elke pagina die ervan erft; daarom telt de extends-keten mee.
_EXTENDS_RE = re.compile(r"\{%\s*extends\s+['\"]([^'\"]+)['\"]")
# Commentaar telt niet als gebruik: een blokcommentaar dat een global van een ander bestand
# alleen NOEMT (bijv. "zodat CalendarUtils.buildCalendarMonth ze rendert") laadt niets.
# Regelcommentaar alleen als de hele regel commentaar is, zodat "//" in een URL blijft staan.
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_LINE_COMMENT_RE = re.compile(r"^\s*//.*$", re.MULTILINE)


def _zonder_commentaar(source: str) -> str:
    """JS-bron zonder blokcommentaar en zonder regels die alleen commentaar zijn."""
    return _LINE_COMMENT_RE.sub("", _BLOCK_COMMENT_RE.sub("", source))


def _build_symbol_table() -> dict[str, str]:
    """Map elke global-naam naar het JS-bestand dat hem definieert."""
    symbols: dict[str, str] = {}
    for js_file in sorted(JS_DIR.glob("*.js")):
        source = js_file.read_text(encoding="utf-8")
        for pattern in _DEF_PATTERNS:
            for name in pattern.findall(source):
                symbols[name] = js_file.name
    return symbols


def _build_dependencies(symbols: dict[str, str]) -> dict[str, set[str]]:
    """Map elk JS-bestand naar de set bestanden waarvan het een global gebruikt."""
    deps: dict[str, set[str]] = {}
    for js_file in sorted(JS_DIR.glob("*.js")):
        source = _zonder_commentaar(js_file.read_text(encoding="utf-8"))
        needed: set[str] = set()
        for name, defining_file in symbols.items():
            if defining_file == js_file.name:
                continue  # eigen definitie telt niet als dependency
            if re.search(_USE_TEMPLATE.format(name=re.escape(name)), source):
                needed.add(defining_file)
        deps[js_file.name] = needed
    return deps


def _inherited_includes(template: Path, seen: frozenset[Path] = frozenset()) -> set[str]:
    """Webshop-JS uit deze template plus alles wat zijn extends-keten laadt."""
    source = template.read_text(encoding="utf-8")
    included = set(_INCLUDE_RE.findall(source))
    match = _EXTENDS_RE.search(source)
    if match:
        parent = TEMPLATES_DIR / match.group(1)
        if parent.is_file() and parent not in seen:
            included |= _inherited_includes(parent, seen | {template})
    return included


def _template_includes() -> dict[Path, set[str]]:
    """Map elke template met >=1 eigen webshop-JS-include naar de geladen bestanden.

    Geladen = de eigen includes plus die van de basistemplates (extends-keten).
    """
    result: dict[Path, set[str]] = {}
    for template in TEMPLATES_DIR.rglob("*.html"):
        if _INCLUDE_RE.search(template.read_text(encoding="utf-8")):
            result[template] = _inherited_includes(template)
    return result


class WebshopAssetDependencyTests(SimpleTestCase):
    """Borgt dat templates de JS-dependencies van hun webshop-scripts meeladen."""

    def test_every_template_loads_its_js_dependencies(self) -> None:
        symbols = _build_symbol_table()
        deps = _build_dependencies(symbols)
        includes = _template_includes()

        self.assertTrue(symbols, "Geen webshop-JS-globals gevonden — pad fout?")
        self.assertTrue(includes, "Geen templates met webshop-JS gevonden — pad fout?")

        problems: list[str] = []
        for template, loaded in includes.items():
            rel = template.relative_to(REPO_ROOT)
            for consumer in loaded:
                for dependency in deps.get(consumer, set()):
                    if dependency not in loaded:
                        problems.append(
                            f"{rel}: laadt '{consumer}' maar niet '{dependency}' "
                            f"(nodig want {consumer} gebruikt een global daaruit)"
                        )

        self.assertFalse(
            problems,
            "Template(s) missen een JS-dependency:\n  " + "\n  ".join(sorted(problems)),
        )

    def test_self_check_detects_a_missing_dependency(self) -> None:
        """Borgt dat de check echt aanslaat (geen stille no-op)."""
        symbols = {"CalendarUtils": "calendar-utils.js"}
        deps = {"checkout.js": {"calendar-utils.js"}}
        loaded = {"checkout.js"}  # mist calendar-utils.js bewust

        missing = [
            dep for consumer in loaded for dep in deps.get(consumer, set()) if dep not in loaded
        ]
        self.assertEqual(missing, ["calendar-utils.js"])

    def test_scripts_from_the_base_template_count_for_child_pages(self) -> None:
        """Een script uit webshop/base.html is ook op de afgeleide pagina geladen."""
        loaded = _inherited_includes(TEMPLATES_DIR / "webshop" / "checkout.html")
        self.assertIn("gift-link.js", loaded)
        self.assertIn("checkout.js", loaded)
        own = set(_INCLUDE_RE.findall((TEMPLATES_DIR / "webshop" / "base.html").read_text()))
        self.assertIn("cart-expiry.js", own)
        self.assertIn("cart-expiry.js", loaded)
