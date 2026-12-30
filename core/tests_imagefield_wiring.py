"""B4b: borgt dat de user-upload ImageFields de content-validator als vangnet dragen.

De upload-deuren (forms.ImageField / serializers) valideren al aan de voordeur; deze
model-veld-validator is de tweede laag voor callers die de voordeur overslaan (admin,
directe save). Wiring-test: goedkoop en pure, het gedrag zelf staat in
`core.tests_validators`.
"""

from __future__ import annotations

from typing import Any
from unittest import TestCase

from django.db.models import Field, Model

from core.validators import validate_uploaded_image


class ImageFieldValidatorWiringTests(TestCase):
    def _field(self, model: type[Model], field_name: str) -> Field[Any, Any]:
        field = model._meta.get_field(field_name)
        assert isinstance(field, Field)
        return field

    def _assert_wired(self, model: type[Model], field_name: str) -> None:
        self.assertIn(
            validate_uploaded_image,
            self._field(model, field_name).validators,
            f"{model.__name__}.{field_name} mist validate_uploaded_image",
        )

    def test_brandkit_user_upload_images_wired(self) -> None:
        from branding.models import BrandKit

        for name in ("logo", "hero_image", "about_image", "welcome_image", "packbon_logo"):
            self._assert_wired(BrandKit, name)

    def test_showcasecard_image_wired(self) -> None:
        from branding.models import ShowcaseCard

        self._assert_wired(ShowcaseCard, "image")

    def test_product_images_wired(self) -> None:
        from products.models import Product

        self._assert_wired(Product, "image")
        self._assert_wired(Product, "image_secondary")

    def test_auto_generated_icons_not_wired(self) -> None:
        """favicon/apple_touch_icon zijn code-gegenereerd (geen upload): bewust niet gewired."""
        from branding.models import BrandKit

        for name in ("favicon", "apple_touch_icon"):
            self.assertNotIn(validate_uploaded_image, self._field(BrandKit, name).validators)
