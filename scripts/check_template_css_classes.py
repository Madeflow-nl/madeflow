#!/usr/bin/env python3
"""Class-gate: elke statische CSS-class in een backoffice/kassa-template moet
bestaan in de geladen CSS van dat gezicht (of in de allowlist).

De extractie zit in twee herbruikbare functies (classes_in_css,
classes_in_template) zodat een latere dode-CSS-opruimtool (omgekeerde gate) ze
kan hergebruiken. Webshop-templates zijn bewust buiten scope (page-eigen
<style>-parsing, besluit van de productowner 11 juni).

Aanroep: check_template_css_classes.py <template-pad> [<template-pad> ...]
Exit 1 als een template een class gebruikt die nergens in de gezicht-CSS of de
allowlist staat. Fail-closed: een onleesbare allowlist blokkeert (lege set).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALLOWLIST_FILE = ROOT / "scripts" / "template_class_allowlist.json"

# CSS-bronnen per gezicht. Backoffice = alle static/css/ (webshop leeft apart in
# static/webshop/css/ en valt dus vanzelf buiten deze set). Kassa = de drie
# bestanden die de kassa-shell echt laadt, incl. het gedeelde inline-blok.
_BEHEER_DIR = ROOT / "static" / "css" / "beheer"
BACKOFFICE_CSS = sorted(
    p for p in (ROOT / "static" / "css").rglob("*.css") if _BEHEER_DIR not in p.parents
)
# Beheer = de pa-*-schil (neutrale beheerschil + AI-receptimport) die de stylesheets
# in static/css/beheer/ laadt. Eigen gezicht, zodat die templates wel getoetst
# worden (de private platform_admin-templates blijven buiten scope, zie _EXCLUDED).
BEHEER_CSS = sorted(_BEHEER_DIR.glob("*.css"))
_BEHEER_PATHS = ("templates/beheer/", "templates/recipes/import/")
KASSA_CSS = [
    ROOT / "static" / "css" / "backoffice" / "pos.css",
    ROOT / "static" / "css" / "kassa" / "cluster_b.css",
    ROOT / "static" / "css" / "kassa" / "categorie_paneel.css",
    ROOT / "static" / "css" / "kassa" / "pin_login.css",
    ROOT / "static" / "css" / "kassa" / "vrije_verkoop.css",
    ROOT / "static" / "css" / "kassa" / "tafels.css",
    ROOT / "static" / "css" / "kassa" / "zaal.css",
    ROOT / "static" / "css" / "kassa" / "tafel_paneel.css",
    ROOT / "static" / "css" / "kassa" / "open_tafels.css",
    ROOT / "static" / "css" / "kassa" / "uitverkocht.css",
    ROOT / "static" / "css" / "kassa" / "bitcoin.css",
    ROOT / "static" / "css" / "kassa" / "losse_bon.css",
    ROOT / "static" / "css" / "kassa" / "korting.css",
    ROOT / "static" / "css" / "kassa" / "keuzeblad.css",
    ROOT / "static" / "css" / "kassa" / "uitstraling.css",
    ROOT / "static" / "css" / "kassa" / "kassa_stijl.css",
    ROOT / "static" / "css" / "kassa" / "kop.css",
    ROOT / "static" / "css" / "kassa" / "tegels.css",
    ROOT / "static" / "css" / "kassa" / "bon.css",
    ROOT / "static" / "css" / "kassa" / "zaal_demo.css",
    ROOT / "static" / "css" / "kassa" / "handheld.css",
    ROOT / "static" / "css" / "kassa" / "handheld_verkoop.css",
    ROOT / "static" / "css" / "kassa" / "handheld_zaal.css",
    ROOT / "static" / "css" / "kassa" / "handheld_blad.css",
    ROOT / "static" / "css" / "kassa" / "handheld_betalen.css",
    ROOT / "static" / "css" / "kassa" / "handheld_vensters.css",
    ROOT / "static" / "css" / "kassa" / "handheld_pin.css",
    ROOT / "static" / "css" / "kassa" / "handheld_tik.css",
    ROOT / "static" / "css" / "kassa" / "vensters.css",
    ROOT / "static" / "css" / "kassa" / "splitsen.css",
    ROOT / "static" / "css" / "kassa" / "orders_demo.css",
    ROOT / "static" / "css" / "kassa" / "pinbon.css",
    # De gedeelde picker laadt de Diversen-modal-stijl ook op de kassa; de
    # kortingsmodal (templates/kassa/_korting_modal.html) hergebruikt die.
    ROOT / "static" / "css" / "components" / "_picker_diversen.css",
    # Idem de voorraadchip: de kiezer laadt hem, de kassategel (kassa/_tegel.html) toont hem.
    ROOT / "static" / "css" / "components" / "_picker_voorraad.css",
    ROOT / "static" / "css" / "kassa" / "factuur.css",
    ROOT / "static" / "css" / "kassa" / "reserveringsmelding.css",
    ROOT / "static" / "css" / "kassa" / "offline.css",
    ROOT / "static" / "css" / "kassa" / "bonprinter.css",
    ROOT / "static" / "css" / "kassa" / "dagrapport.css",
    ROOT / "static" / "css" / "kassa" / "profiel.css",
    ROOT / "kassa" / "templates" / "kassa" / "_shell_styles.html",
]

_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_CSS_CLASS = re.compile(r"\.(-?[_a-zA-Z][\w-]*)")
# class="..." / class='...' maar NIET :class / x-bind:class: de char vlak voor
# 'class' mag geen ':' of woord-/koppelteken zijn (dan is het een binding).
_CLASS_ATTR_DQ = re.compile(r'(?<![:\w-])class\s*=\s*"([^"]*)"')
_CLASS_ATTR_SQ = re.compile(r"(?<![:\w-])class\s*=\s*'([^']*)'")
_DJANGO_TAG = re.compile(r"\{%.*?%\}|\{\{.*?\}\}", re.DOTALL)
_STYLE_BLOCK = re.compile(r"<style[^>]*>(.*?)</style>", re.DOTALL | re.IGNORECASE)
_CLASS_NAME = re.compile(r"-?[_a-zA-Z][\w-]*")


def classes_in_css(text: str) -> set[str]:
    """Alle class-selector-namen uit CSS-tekst (comments eerst gestript)."""
    return set(_CSS_CLASS.findall(_CSS_COMMENT.sub("", text)))


def classes_in_template(html: str) -> set[str]:
    """Gebruikte class-namen in statische class="..."-attributen.

    Slaat :class-bindingen over (negatieve lookbehind) en strip template-tags
    ({% %}/{{ }}) uit de waarde zodat dynamische/expressie-tokens niet meetellen.
    """
    out: set[str] = set()
    for pattern in (_CLASS_ATTR_DQ, _CLASS_ATTR_SQ):
        for value in pattern.findall(html):
            for token in _DJANGO_TAG.sub(" ", value).split():
                if _CLASS_NAME.fullmatch(token):
                    out.add(token)
    return out


def _classes_from_files(paths: list[Path]) -> set[str]:
    out: set[str] = set()
    for p in paths:
        try:
            out |= classes_in_css(Path(p).read_text(encoding="utf-8"))
        except OSError:
            pass
    return out


def _template_defines(html: str) -> set[str]:
    """Classes die het template zelf in een inline <style>-blok definieert."""
    out: set[str] = set()
    for block in _STYLE_BLOCK.findall(html):
        out |= classes_in_css(block)
    return out


_EXTENDS = re.compile(r"""\{%\s*extends\s+["']([^"']+)["']\s*%\}""")


def _resolve_template(name: str) -> Path | None:
    """Vind een {% extends %}-doel (None als het er niet is).

    Eerst ``templates/``, daarna de app-templatemappen (``<app>/templates/``), zoals
    Django's APP_DIRS-loader; bv. ``kassa/403.html`` leeft in ``kassa/templates/``.
    """
    candidate = ROOT / "templates" / name
    if candidate.exists():
        return candidate
    for app_candidate in sorted(ROOT.glob(f"*/templates/{name}")):
        return app_candidate
    return None


def _inherited_defines(html: str, _seen: set[str] | None = None) -> set[str]:
    """Inline-<style>-classes uit de (transitieve) {% extends %}-parents.

    Een child-template laadt runtime de inline CSS van zijn parent, dus die
    classes horen als 'gedefinieerd' te tellen (anders blokkeert de gate een
    gedeelde-base-refactor ten onrechte). Volgt de extends-keten met een
    visited-guard tegen cycli; ontbrekende/onleesbare parent = stil overslaan.
    """
    seen = _seen if _seen is not None else set()
    out: set[str] = set()
    match = _EXTENDS.search(html)
    if match is None:
        return out
    name = match.group(1)
    if name in seen:
        return out
    seen.add(name)
    parent = _resolve_template(name)
    if parent is None:
        return out
    try:
        parent_html = parent.read_text(encoding="utf-8")
    except OSError:
        return out
    out |= _template_defines(parent_html)
    out |= _inherited_defines(parent_html, seen)
    return out


def load_allowlist() -> set[str]:
    """Allowlist (class-namen). Fail-closed: onleesbaar -> lege set -> blokkeert."""
    try:
        data = json.loads(ALLOWLIST_FILE.read_text(encoding="utf-8"))
        return set(data.get("allowlist", []))
    except (OSError, ValueError):
        return set()


# Buiten scope (eigen/meta-gezicht met eigen CSS, besluit van de productowner 11 juni: alleen
# backoffice + kassa). Webshop = aparte stylesheet; platform_mail/platform_admin
# = het pa-*-systeem in static/css/beheer/ en static/platform_admin/; de styleguide-face-pagina's laden
# bewust cross-gezicht-CSS en demonstreren juist die andere gezichten.
_EXCLUDED = (
    "templates/webshop/",
    "/webshop/",
    "platform_mail/",
    "platform_admin/",
    "backoffice/styleguide/",
    # Gedeelde Turnstile-widget-partial: `cf-turnstile` is een externe Cloudflare-
    # class (door hun api.js gestyled), staat bewust niet in onze CSS.
    "templates/includes/_turnstile.html",
)


def _is_excluded(path: str) -> bool:
    return any(part in path for part in _EXCLUDED)


def _is_kassa(path: str) -> bool:
    # Kassa-templates leven in templates/kassa/ EN kassa/templates/kassa/.
    return "kassa/" in path


def _is_beheer(path: str) -> bool:
    return any(part in path for part in _BEHEER_PATHS)


def missing_for(template_path: str, allowlist: set[str]) -> set[str]:
    """Classes in dit template die nergens in de gezicht-CSS of allowlist staan."""
    if _is_excluded(template_path):
        return set()
    try:
        html = (ROOT / template_path).read_text(encoding="utf-8")
    except OSError:
        return set()
    if _is_beheer(template_path):
        base = BEHEER_CSS
    elif _is_kassa(template_path):
        base = KASSA_CSS
    else:
        base = BACKOFFICE_CSS
    defined = _classes_from_files(base) | _template_defines(html) | _inherited_defines(html)
    return {c for c in classes_in_template(html) if c not in defined and c not in allowlist}


def main(argv: list[str]) -> int:
    paths = [p for p in argv[1:] if p.endswith(".html")]
    if not paths:
        return 0
    allowlist = load_allowlist()
    violations = {p: m for p in paths if (m := missing_for(p, allowlist))}
    if not violations:
        return 0
    print("\n=== GEBLOKKEERD: onbekende CSS-class(es) in template(s) ===\n")
    for tp in sorted(violations):
        print(f"  {tp}")
        for c in sorted(violations[tp]):
            print(f"      .{c}")
    print("\nElke class moet bestaan in de geladen CSS van zijn gezicht (grep-first).")
    print("Echt dynamisch/JS-toegevoegd? Voeg de class met reden toe aan")
    print(f"  {ALLOWLIST_FILE.relative_to(ROOT)}  (shrink-only).\n")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
