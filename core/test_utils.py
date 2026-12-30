"""Shared test utilities for the bakery backoffice."""

from __future__ import annotations

import shutil
import tempfile

from django.test import TestCase, override_settings


class TempMediaMixin(TestCase):
    """
    Mixin for TestCases that create media files (PDFs, images).

    Redirects MEDIA_ROOT to a temp directory that is automatically
    cleaned up after the test class finishes.

    Usage:
        class MyTest(TempMediaMixin, TestCase):
            def test_pdf_generation(self):
                ...  # Files go to temp dir, not media/
    """

    _temp_media: str
    _media_override: override_settings

    @classmethod
    def setUpClass(cls) -> None:
        cls._temp_media = tempfile.mkdtemp()
        cls._media_override = override_settings(MEDIA_ROOT=cls._temp_media)
        cls._media_override.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls) -> None:
        super().tearDownClass()
        cls._media_override.disable()
        shutil.rmtree(cls._temp_media, ignore_errors=True)


def delete_all_tenants() -> None:
    """Delete all tenants, cleaning up PROTECT-ed recipe data first."""
    from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient

    RecipeComposition.objects.all().delete()
    RecipeIngredient.objects.all().delete()
    Recipe.objects.all().delete()
    Ingredient.objects.all().delete()

    from core.models import Tenant

    Tenant.objects.all().delete()
