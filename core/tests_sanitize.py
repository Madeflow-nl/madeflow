"""Tests for HTML sanitization (SEC-05)."""

from __future__ import annotations

from html.parser import HTMLParser

from django.test import SimpleTestCase

from core.sanitize import sanitize_html


class _AttributeCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.names: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.names.extend(name.casefold() for name, _value in attrs)


def _attribute_names(html: str) -> list[str]:
    parser = _AttributeCollector()
    parser.feed(html)
    return parser.names


class SanitizeHtmlBasicTest(SimpleTestCase):
    """Verify that sanitize_html strips dangerous HTML while keeping safe tags."""

    def test_allowed_tags_preserved(self) -> None:
        html = "<p><strong>tekst</strong></p>"
        self.assertEqual(sanitize_html(html), html)

    def test_script_tag_stripped(self) -> None:
        html = "<script>alert('xss')</script>"
        self.assertEqual(sanitize_html(html), "alert('xss')")

    def test_onclick_attribute_stripped(self) -> None:
        html = "<p onclick=\"alert('xss')\">tekst</p>"
        self.assertEqual(sanitize_html(html), "<p>tekst</p>")

    def test_javascript_href_stripped(self) -> None:
        html = "<a href=\"javascript:alert('xss')\">link</a>"
        self.assertEqual(sanitize_html(html), "<a>link</a>")

    def test_safe_href_preserved(self) -> None:
        html = '<a href="https://example.com">link</a>'
        self.assertEqual(sanitize_html(html), html)

    def test_empty_string(self) -> None:
        self.assertEqual(sanitize_html(""), "")

    def test_plain_text_unchanged(self) -> None:
        text = "Wij bakken al sinds 1987."
        self.assertEqual(sanitize_html(text), text)


class SanitizeHtmlImageTest(SimpleTestCase):
    """Verify img tags with safe attributes pass through."""

    def test_img_with_src_alt(self) -> None:
        html = '<img src="https://example.com/foto.jpg" alt="test">'
        self.assertEqual(sanitize_html(html), html)

    def test_img_with_dimensions(self) -> None:
        html = '<img src="https://example.com/foto.jpg" alt="test" width="400" height="300">'
        self.assertEqual(sanitize_html(html), html)

    def test_img_data_uri_stripped(self) -> None:
        html = '<img src="data:text/html,<script>alert(1)</script>">'
        result = sanitize_html(html)
        self.assertNotIn("data:", result)

    def test_img_onerror_stripped(self) -> None:
        html = '<img src="x" onerror="alert(1)">'
        self.assertEqual(sanitize_html(html), '<img src="x">')

    def test_img_onload_stripped(self) -> None:
        html = '<img src="https://ok.jpg" onload="alert(1)">'
        self.assertEqual(sanitize_html(html), '<img src="https://ok.jpg">')


class SanitizeHtmlDivStyleTest(SimpleTestCase):
    """Verify div/style attribute filtering."""

    def test_div_flex_layout(self) -> None:
        html = '<div style="display:flex;gap:30px;">content</div>'
        result = sanitize_html(html)
        self.assertIn("display: flex", result)
        self.assertIn("gap: 30px", result)

    def test_div_id_preserved(self) -> None:
        html = '<div id="Educatie">section</div>'
        self.assertEqual(sanitize_html(html), html)

    def test_div_class_page_prefix_preserved(self) -> None:
        html = '<div class="page-row">row</div>'
        self.assertEqual(sanitize_html(html), html)

    def test_div_class_multiple_page_prefix(self) -> None:
        html = '<div class="page-row page-wide">content</div>'
        self.assertEqual(sanitize_html(html), html)

    def test_div_class_evil_stripped(self) -> None:
        html = '<div class="evil-class">content</div>'
        self.assertEqual(sanitize_html(html), "<div>content</div>")

    def test_div_class_mixed_prefix(self) -> None:
        """Only page- prefixed classes survive."""
        html = '<div class="page-row evil other page-col">content</div>'
        self.assertEqual(
            sanitize_html(html),
            '<div class="page-row page-col">content</div>',
        )

    def test_position_absolute_stripped(self) -> None:
        html = '<div style="position:absolute;color:red">text</div>'
        result = sanitize_html(html)
        self.assertNotIn("position", result)
        self.assertIn("color: red", result)

    def test_position_fixed_stripped(self) -> None:
        html = '<div style="position:fixed;z-index:9999;width:100%">text</div>'
        result = sanitize_html(html)
        self.assertNotIn("position", result)
        self.assertNotIn("z-index", result)
        self.assertIn("width: 100%", result)

    def test_empty_style_attr_removed(self) -> None:
        """When all CSS properties are stripped, the style attr is removed."""
        html = '<div style="position:fixed">text</div>'
        self.assertEqual(sanitize_html(html), "<div>text</div>")


class SanitizeHtmlNewTagsTest(SimpleTestCase):
    """Verify figure, figcaption, hr pass through."""

    def test_figure_figcaption(self) -> None:
        html = '<figure><img src="https://example.com/pic.jpg" alt="pic"><figcaption>Caption</figcaption></figure>'
        self.assertEqual(sanitize_html(html), html)

    def test_hr_preserved(self) -> None:
        html = "<p>before</p><hr><p>after</p>"
        self.assertEqual(sanitize_html(html), html)


class SanitizeHtmlXSSTest(SimpleTestCase):
    """Dedicated XSS vector test suite — at least 15 vectors."""

    def test_script_tag(self) -> None:
        result = sanitize_html("<script>alert(1)</script>")
        self.assertNotIn("<script", result)

    def test_img_onerror(self) -> None:
        result = sanitize_html("<img src=x onerror=alert(1)>")
        self.assertNotIn("onerror", result)

    def test_style_background_url_javascript(self) -> None:
        result = sanitize_html('<div style="background:url(javascript:alert(1))">x</div>')
        self.assertNotIn("javascript", result)

    def test_a_href_javascript(self) -> None:
        result = sanitize_html('<a href="javascript:alert(1)">click</a>')
        self.assertNotIn("javascript", result)

    def test_a_href_javascript_encoded(self) -> None:
        """HTML entity encoded javascript: in href."""
        result = sanitize_html('<a href="&#106;avascript:alert(1)">click</a>')
        self.assertNotIn("javascript", result.lower())
        self.assertNotIn("&#106;", result)

    def test_iframe_stripped(self) -> None:
        result = sanitize_html('<iframe src="https://evil.com"></iframe>')
        self.assertNotIn("<iframe", result)
        self.assertNotIn("evil.com", result)

    def test_onclick_on_allowed_tag(self) -> None:
        result = sanitize_html('<p onclick="alert(1)">text</p>')
        self.assertNotIn("onclick", result)

    def test_onmouseover_on_div(self) -> None:
        result = sanitize_html('<div onmouseover="alert(1)">text</div>')
        self.assertNotIn("onmouseover", result)

    def test_onload_on_img(self) -> None:
        result = sanitize_html('<img src="https://ok.jpg" onload="alert(1)">')
        self.assertNotIn("onload", result)

    def test_nested_script_in_div(self) -> None:
        result = sanitize_html("<div><script>alert(1)</script></div>")
        self.assertNotIn("<script", result)

    def test_incomplete_tag(self) -> None:
        result = sanitize_html('<img src="x" onerror="alert(1)')
        self.assertNotIn("onerror", result)

    def test_data_uri_img_src(self) -> None:
        result = sanitize_html('<img src="data:text/html,<script>alert(1)</script>">')
        self.assertNotIn("data:", result)

    def test_css_expression(self) -> None:
        result = sanitize_html('<div style="width:expression(alert(1))">x</div>')
        self.assertNotIn("expression", result)

    def test_css_url_function(self) -> None:
        result = sanitize_html('<div style="background:url(evil.jpg)">x</div>')
        self.assertNotIn("url(", result)

    def test_layout_breaking_css_stripped(self) -> None:
        """position:fixed + z-index combo should be blocked."""
        result = sanitize_html('<img src="https://ok.jpg" style="position:fixed;z-index:9999">')
        self.assertNotIn("position", result)
        self.assertNotIn("z-index", result)

    def test_style_import(self) -> None:
        result = sanitize_html('<div style="color:red;import something">x</div>')
        # import is not a valid CSS property, should be stripped
        self.assertNotIn("import", result)

    def test_svg_onload(self) -> None:
        result = sanitize_html('<svg onload="alert(1)">x</svg>')
        self.assertNotIn("<svg", result)
        self.assertNotIn("onload", result)

    def test_math_tag(self) -> None:
        result = sanitize_html("<math><mi>x</mi></math>")
        self.assertNotIn("<math", result)

    def test_form_tag(self) -> None:
        result = sanitize_html('<form action="https://evil.com"><input type="submit"></form>')
        self.assertNotIn("<form", result)
        self.assertNotIn("<input", result)


class SanitizeHtmlProtocolTest(SimpleTestCase):
    """Verify protocol whitelist on href and src."""

    def test_https_href_allowed(self) -> None:
        html = '<a href="https://example.com">link</a>'
        self.assertEqual(sanitize_html(html), html)

    def test_mailto_href_allowed(self) -> None:
        html = '<a href="mailto:info@example.com">email</a>'
        self.assertEqual(sanitize_html(html), html)

    def test_tel_href_allowed(self) -> None:
        html = '<a href="tel:+31612345678">bel</a>'
        self.assertEqual(sanitize_html(html), html)

    def test_http_href_stripped(self) -> None:
        """Plain http is not in the allowed protocol list."""
        result = sanitize_html('<a href="http://example.com">link</a>')
        self.assertNotIn("http://example.com", result)

    def test_https_img_src_allowed(self) -> None:
        html = '<img src="https://example.com/pic.jpg" alt="pic">'
        self.assertEqual(sanitize_html(html), html)

    def test_ftp_href_stripped(self) -> None:
        result = sanitize_html('<a href="ftp://files.example.com/file.txt">dl</a>')
        self.assertNotIn("ftp:", result)


class SanitizeHtmlAttributeSerializationTest(SimpleTestCase):
    """De postprocessor mag gedecodeerde attribuutwaarden niet als markup terugschrijven."""

    def test_quote_entities_vormen_geen_event_attribuut(self) -> None:
        for entity in ("&quot;", "&#34;", "&#x22;"):
            with self.subTest(entity=entity):
                raw = (
                    f'<div class="page-row" id="safe{entity} '
                    f'onmouseover={entity}alert(1)">x</div>'
                )
                result = sanitize_html(raw)
                self.assertNotIn("onmouseover", _attribute_names(result))
                self.assertIn("&quot;", result)

    def test_class_op_later_element_heropent_title_niet(self) -> None:
        raw = (
            '<a title="safe&quot; onmouseover=&quot;alert(1)">x</a>' '<div class="page-row">y</div>'
        )

        result = sanitize_html(raw)

        self.assertNotIn("onmouseover", _attribute_names(result))
        self.assertIn("&quot;", result)

    def test_gemengde_case_event_attribuut_blijft_geblokkeerd(self) -> None:
        raw = '<DIV CLASS="page-row" ID="safe&#x22; OnMouseOver=&#x22;alert(1)">x</DIV>'

        result = sanitize_html(raw)

        self.assertNotIn("onmouseover", _attribute_names(result))

    def test_quote_entity_in_class_blijft_binnen_class(self) -> None:
        raw = '<div class="page-row&quot; onmouseover=&quot;alert(1)">x</div>'

        result = sanitize_html(raw)

        self.assertNotIn("onmouseover", _attribute_names(result))
        self.assertIn('class="page-row&quot;"', result)

    def test_quote_entity_in_style_blijft_binnen_style(self) -> None:
        raw = '<div class="page-row" style="color:red&quot; onmouseover=&quot;alert(1)">x</div>'

        result = sanitize_html(raw)

        self.assertNotIn("onmouseover", _attribute_names(result))
        self.assertIn("&amp;quot", result)

    def test_gemengde_case_javascript_scheme_blijft_geblokkeerd(self) -> None:
        raw = '<a href="JaVaScRiPt:alert(1)">x</a><div class="page-row">y</div>'

        result = sanitize_html(raw)

        self.assertNotIn("href", _attribute_names(result))

    def test_toegestane_class_en_style_output_blijft_gelijk(self) -> None:
        raw = '<div class="page-row other page-wide" ' 'style="color:red;position:fixed">x</div>'

        self.assertEqual(
            sanitize_html(raw),
            '<div class="page-row page-wide" style="color: red">x</div>',
        )

    def test_legitieme_quotes_in_title_blijven_geescaped(self) -> None:
        raw = '<a title="Bakker &quot;De Zon&quot;">x</a><div class="page-row">y</div>'

        result = sanitize_html(raw)

        self.assertEqual(
            result,
            '<a title="Bakker &quot;De Zon&quot;">x</a><div class="page-row">y</div>',
        )
