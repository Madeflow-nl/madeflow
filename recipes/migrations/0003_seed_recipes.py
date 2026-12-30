"""Data migration: placeholder for old seed recipe migration."""

from __future__ import annotations

from django.db import migrations


class Migration(migrations.Migration):
    """
    This migration was originally for seeding the Liberté recipe using
    the old RecipeBlock model. It's now empty because:
    1. The models are replaced in 0004_refactor_models
    2. New seed data is added in 0005_seed_recipes

    Keeping this migration to preserve migration history.
    """

    dependencies = [
        ("recipes", "0002_seed_ingredients"),
    ]

    operations = []
