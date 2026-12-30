"""Contract voor voorbereide eigen inhoud (COMMIT_30)."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from core.test_base import MadeFlowTestCase
from core.translation_content import (
    CONTENT_FIELDS,
    ContentContractError,
    ContentField,
    PreparedText,
    canonical_text,
    content_field,
    object_source_hash,
    source_hash,
    validate_prepared_text,
)
from products.models import Product, ProductPrice

BRON = "Desembrood van 800 g, {naam} bakt het op %(dag)s.\r\nBewaar 2 dagen.  "
VERTALING = "Sourdough loaf of 800 g, {naam} bakes it on %(dag)s.\nKeeps for 2 days."


def prepared(**changes: object) -> PreparedText:
    values: dict[str, object] = {
        "kind": "product",
        "field": "description",
        "language": "en",
        "source_hash": source_hash("product", "description", BRON),
        "translation_version": 1,
        "text": VERTALING,
    }
    values.update(changes)
    return PreparedText(**values)  # type: ignore[arg-type]


class TranslationContentContractTests(MadeFlowTestCase):
    def assertRefused(self, code: str, item: PreparedText, source: str = BRON) -> None:
        with self.assertRaises(ContentContractError) as caught:
            validate_prepared_text(item, current_source=source)
        self.assertEqual(caught.exception.code, code)

    def test_valid_translation_is_canonicalised_and_keeps_placeholders(self) -> None:
        result = validate_prepared_text(
            prepared(
                text=" Sourdough loaf of 800 g, {naam} bakes it on %(dag)s.\r\nKeeps for 2 days.\n"
            ),
            current_source=BRON,
        )
        self.assertEqual(result.text, VERTALING)
        self.assertEqual((result.language, result.translation_version), ("en", 1))
        self.assertEqual(result.source_hash, source_hash("product", "description", BRON))

    def test_canonical_source_ignores_line_endings_outer_space_and_unicode_form(self) -> None:
        self.assertEqual(canonical_text("Café\r\n", "plain"), "Café")
        self.assertEqual(
            source_hash("product", "description", "  Brood\r\n"),
            source_hash("product", "description", "Brood"),
        )
        self.assertNotEqual(
            source_hash("product", "description", "Brood"),
            source_hash("product", "short_description", "Brood"),
        )

    def test_unknown_kind_or_field_is_refused(self) -> None:
        self.assertRefused("unknown_field", prepared(field="price"))
        self.assertRefused("unknown_field", prepared(field="allergens"))
        self.assertRefused("unknown_field", prepared(kind="auth.User", field="username"))
        with self.assertRaises(ContentContractError):
            content_field("product", "sku")

    def test_product_name_is_a_proper_name_and_never_translated(self) -> None:
        # 2026-11-08 "1a": "Pain aux céréales" blijft zo (COMMIT_42C002).
        self.assertRefused("unknown_field", prepared(field="name", text="Seed bread"))
        self.assertNotIn("name", CONTENT_FIELDS["product"])
        self.assertIn("name", CONTENT_FIELDS["category"])
        self.assertIn("name", CONTENT_FIELDS["option"])

    def test_wrong_or_stale_hash_is_refused(self) -> None:
        self.assertRefused("stale_source", prepared(source_hash="0" * 64))
        self.assertRefused("stale_source", prepared(source_hash="niet-een-hash"))
        self.assertRefused("stale_source", prepared(), source=BRON + " Nu met noten.")

    def test_unsupported_language_and_dutch_source_are_refused(self) -> None:
        for language in ("es", "", "nl", "nl-NL", None):
            with self.subTest(language=language):
                self.assertRefused("unsupported_language", prepared(language=language))
        self.assertEqual(validate_prepared_text(prepared(language="FR"), BRON).language, "fr")

    def test_version_must_be_a_positive_integer(self) -> None:
        for version in (0, -1, "1", True, 1.5):
            with self.subTest(version=version):
                self.assertRefused("invalid_version", prepared(translation_version=version))

    def test_unsafe_markup_is_refused(self) -> None:
        self.assertRefused("unsafe_markup", prepared(text=VERTALING + "<script>alert(1)</script>"))
        self.assertRefused("unsafe_markup", prepared(text="<b>" + VERTALING + "</b>"))

    def test_html_field_accepts_safe_markup_and_refuses_what_the_sanitizer_changes(self) -> None:
        html_field = {"pagina": {"body": ContentField("pages.Page", "body", "html")}}
        source = "<p>Open op <strong>zaterdag</strong> tot 17 uur.</p>"
        with patch.dict(CONTENT_FIELDS, html_field):
            item = prepared(
                kind="pagina",
                field="body",
                source_hash=source_hash("pagina", "body", source),
                text="<p>Open on <strong>Saturday</strong> until 17h.</p>",
            )
            self.assertIn("<strong>", validate_prepared_text(item, source).text)
            for unsafe in (
                '<p onclick="x()">Open until 17h.</p>',
                "<p>Open until 17h.</p><script>x()</script>",
                '<a href="javascript:x()">17</a>',
            ):
                with self.subTest(unsafe=unsafe):
                    self.assertRefused(
                        "unsafe_markup", prepared(**{**item.__dict__, "text": unsafe}), source
                    )

    def test_placeholders_and_numbers_must_match_the_source(self) -> None:
        self.assertRefused(
            "placeholder_mismatch", prepared(text=VERTALING.replace("{naam}", "{name}"))
        )
        self.assertRefused(
            "placeholder_mismatch", prepared(text=VERTALING.replace("%(dag)s", "Monday"))
        )
        self.assertRefused("number_mismatch", prepared(text=VERTALING.replace("800", "900")))
        self.assertRefused(
            "number_mismatch", prepared(text=VERTALING.replace("2 days", "two days"))
        )

    def test_decimal_separator_may_follow_the_language(self) -> None:
        source = "Per stuk 4,50 euro."
        item = prepared(
            source_hash=source_hash("product", "description", source),
            text="4.50 euros each.",
        )
        self.assertEqual(validate_prepared_text(item, source).text, "4.50 euros each.")

    def test_empty_and_too_long_text_are_refused(self) -> None:
        self.assertRefused("empty_text", prepared(text="  \n "))
        short = "Kort."
        item = prepared(
            field="short_description",
            source_hash=source_hash("product", "short_description", short),
            text="x" * 161,
        )
        self.assertRefused("too_long", item, source=short)

    def test_price_and_stock_changes_keep_the_text_hash(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant,
            name="Desem",
            description=BRON,
            vat_category=self.vat_laag,
        )
        before = object_source_hash(product, "product", "description")
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("4.50")
        )
        ProductPrice.objects.filter(product=product).update(price=Decimal("5.25"))
        product.is_active = False
        product.save()
        product.refresh_from_db()
        self.assertEqual(object_source_hash(product, "product", "description"), before)
        product.description = BRON + " Met noten."
        self.assertNotEqual(object_source_hash(product, "product", "description"), before)

    def test_source_object_must_match_the_kind(self) -> None:
        with self.assertRaises(ContentContractError) as caught:
            object_source_hash(self.customer, "product", "description")
        self.assertEqual(caught.exception.code, "wrong_object")
