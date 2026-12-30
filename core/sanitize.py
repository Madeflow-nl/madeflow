"""HTML sanitization utilities."""

from __future__ import annotations

import re
from html import escape as escape_html
from html.parser import HTMLParser
from typing import Any

import bleach

#: Tags considered safe for rich-text content entered by tenant admins.
ALLOWED_TAGS: list[str] = [
    "p",
    "br",
    "strong",
    "em",
    "b",
    "i",
    "a",
    "ul",
    "ol",
    "li",
    "h2",
    "h3",
    "h4",
    "blockquote",
    "span",
    "img",
    "div",
    "figure",
    "figcaption",
    "hr",
]

#: Attributes allowed per tag (for bleach).
ALLOWED_ATTRIBUTES: dict[str, list[str]] = {
    "a": ["href", "title", "style"],
    "img": ["src", "alt", "width", "height", "style"],
    "div": ["style", "class", "id"],
    "p": ["style", "class"],
    "span": ["style"],
    "h2": ["style", "class", "id"],
    "h3": ["style", "class", "id"],
    "h4": ["style", "class", "id"],
}

#: Protocols allowed in ``href`` and ``src`` attributes.
ALLOWED_PROTOCOLS: list[str] = ["https", "mailto", "tel"]

# ---------------------------------------------------------------------------
# CSS property filter (no tinycss2 dependency)
# ---------------------------------------------------------------------------

#: CSS properties allowed inside ``style`` attributes.
ALLOWED_CSS_PROPERTIES: set[str] = {
    "display",
    "flex-direction",
    "gap",
    "align-items",
    "justify-content",
    "flex",
    "flex-wrap",
    "width",
    "max-width",
    "height",
    "margin",
    "margin-top",
    "margin-bottom",
    "margin-left",
    "margin-right",
    "padding",
    "padding-top",
    "padding-bottom",
    "padding-left",
    "padding-right",
    "text-align",
    "font-size",
    "font-style",
    "font-weight",
    "font-family",
    "line-height",
    "color",
    "border",
    "border-radius",
    "letter-spacing",
    "object-fit",
    "text-decoration",
    "background",
    "background-color",
}

#: CSS values that are never allowed (case-insensitive check).
_CSS_FORBIDDEN_RE: re.Pattern[str] = re.compile(
    r"url\s*\(|expression\s*\(|javascript:|import\s",
    re.IGNORECASE,
)


def _sanitize_style(value: str) -> str:
    """Return *value* with only whitelisted CSS properties and safe values."""
    clean_parts: list[str] = []
    for declaration in value.split(";"):
        declaration = declaration.strip()
        if not declaration:
            continue
        if ":" not in declaration:
            continue
        prop, _, val = declaration.partition(":")
        prop = prop.strip().lower()
        val = val.strip()
        if prop not in ALLOWED_CSS_PROPERTIES:
            continue
        if _CSS_FORBIDDEN_RE.search(val):
            continue
        clean_parts.append(f"{prop}: {val}")
    return "; ".join(clean_parts)


class _CssSanitizer:
    """Minimal CSS sanitizer compatible with bleach's ``css_sanitizer`` interface.

    Bleach 6.x requires an object with a ``sanitize_css`` method. This
    implementation avoids the ``tinycss2`` dependency while filtering on
    a property whitelist and blocking dangerous value patterns.
    """

    def sanitize_css(self, style: str) -> str:
        return _sanitize_style(style)


_css_sanitizer: Any = _CssSanitizer()

# ---------------------------------------------------------------------------
# Class prefix filter (post-processing)
# ---------------------------------------------------------------------------

#: Only class names with this prefix are kept.
_CLASS_PREFIX = "page-"


def _sanitize_class(value: str) -> str:
    """Return *value* keeping only class names starting with ``page-``."""
    return " ".join(c for c in value.split() if c.startswith(_CLASS_PREFIX))


class _AttrPostProcessor(HTMLParser):
    """Post-processes attribute values in already-safe HTML.

    Bleach handles tag/attribute/protocol/CSS filtering. This parser walks
    the bleach output and applies the ``page-`` prefix filter on class values,
    and strips empty ``style`` attributes left after CSS filtering.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self._pieces: list[str] = []

    def reset(self) -> None:
        super().reset()
        self._pieces = []

    def get_output(self) -> str:
        return "".join(self._pieces)

    def _build_tag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
        self_closing: bool = False,
    ) -> str:
        parts = [tag]
        for name, value in attrs:
            if value is None:
                parts.append(f" {name}")
                continue
            elif name == "class":
                value = _sanitize_class(value)
                if not value:
                    continue
            elif name == "style" and not value.strip():
                continue
            parts.append(f' {name}="{escape_html(value, quote=True)}"')
        closing = " /" if self_closing else ""
        return "<" + "".join(parts) + closing + ">"

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._pieces.append(self._build_tag(tag, attrs))

    def handle_endtag(self, tag: str) -> None:
        self._pieces.append(f"</{tag}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._pieces.append(self._build_tag(tag, attrs, self_closing=True))

    def handle_data(self, data: str) -> None:
        self._pieces.append(data)

    def handle_entityref(self, name: str) -> None:
        self._pieces.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self._pieces.append(f"&#{name};")

    def handle_comment(self, data: str) -> None:
        pass  # strip comments


def _post_process(html: str) -> str:
    """Filter class values and strip empty style attrs in bleached HTML."""
    if 'class="' not in html and 'style=""' not in html:
        return html
    parser = _AttrPostProcessor()
    parser.feed(html)
    return parser.get_output()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def sanitize_html(raw_html: str) -> str:
    """Sanitize HTML, keeping only safe tags/attributes.

    Strips disallowed tags (their content is preserved) and removes
    dangerous attributes like onclick, onerror, etc.

    Args:
        raw_html: Untrusted HTML input.

    Returns:
        Cleaned HTML string.
    """
    cleaned = bleach.clean(
        raw_html,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        protocols=ALLOWED_PROTOCOLS,
        strip=True,
        css_sanitizer=_css_sanitizer,
    )
    return _post_process(cleaned)
