import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0012_tenant_bank_account_name"),
        ("recipes", "0012_add_recipe_category"),
    ]

    operations = [
        # Step 1: Create the new RecipeCategory model table.
        migrations.CreateModel(
            name="RecipeCategory",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("name", models.CharField(max_length=50)),
                ("color", models.CharField(default="#9a8d7e", max_length=7)),
                ("display_order", models.PositiveIntegerField(default=0)),
                (
                    "tenant",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="recipe_categories",
                        to="core.tenant",
                    ),
                ),
            ],
            options={
                "verbose_name_plural": "recipe categories",
                "ordering": ["display_order", "name"],
                "unique_together": {("tenant", "name")},
            },
        ),
        # Step 2: Drop old CharField category.
        migrations.RemoveField(
            model_name="recipe",
            name="category",
        ),
        # Step 3: Add new ForeignKey category.
        migrations.AddField(
            model_name="recipe",
            name="category",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="recipes",
                to="recipes.recipecategory",
            ),
        ),
    ]
