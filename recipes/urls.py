"""
URL configuration for the recipes app.
"""

from __future__ import annotations

from django.urls import path
from django.views.generic import RedirectView

from recipes import views
from recipes.views import recipe_import

app_name = "recipes"

urlpatterns = [
    # Recepten-import (AI, superuser-only; verhuisd uit platform_admin, D5b)
    path(
        "import/",
        recipe_import.recipe_import_start,
        name="recipe_import_start",
    ),
    path(
        "import/upload/",
        recipe_import.recipe_import_upload,
        name="recipe_import_upload",
    ),
    path(
        "import/<int:import_id>/poll/",
        recipe_import.recipe_import_poll,
        name="recipe_import_poll",
    ),
    path(
        "import/<int:import_id>/review/",
        recipe_import.recipe_import_review,
        name="recipe_import_review",
    ),
    path(
        "import/<int:import_id>/review/edit/",
        recipe_import.recipe_import_edit,
        name="recipe_import_edit",
    ),
    path(
        "import/<int:import_id>/confirm/",
        recipe_import.recipe_import_confirm,
        name="recipe_import_confirm",
    ),
    path(
        "import/<int:import_id>/link-product/",
        recipe_import.recipe_import_link_product,
        name="recipe_import_link_product",
    ),
    path(
        "import/<int:import_id>/confirm-convention/",
        recipe_import.recipe_import_confirm_convention,
        name="recipe_import_confirm_convention",
    ),
    path(
        "import/<int:import_id>/scherm/",
        recipe_import.recipe_import_page,
        name="recipe_import_page",
    ),
    # Recipe list
    path("", views.recipe_list, name="recipe_list"),
    path("<int:pk>/delete/", views.recipe_delete, name="recipe_delete"),
    path("<int:pk>/restore/", views.recipe_restore, name="recipe_restore"),
    # Ingredient management
    path("ingredienten/", views.ingredient_list_page, name="ingredient_list"),
    # Category management
    path("categorieen/", views.recipe_category_list_page, name="category_list"),
    # Recept-detail 1 scherm (Fase 1, naast sheet/wizard; anker: recept-detail-1-scherm.html)
    path("nieuw/", views.recipe_detail_page, name="recipe_detail_new"),
    path("<int:recipe_id>/", views.recipe_detail_page, name="recipe_detail"),
    # Oude sheet/wizard-URLs: vangnet-redirects naar het detail-scherm (Fase 2).
    # Statische pattern_names, geen open-redirect-oppervlak; 302 want de
    # interne links zijn omgezet en dit vangt alleen bookmarks/history.
    path(
        "sheet/",
        RedirectView.as_view(pattern_name="recipes:recipe_detail_new", permanent=False),
        name="recipe_sheet",
    ),
    path(
        "sheet/<int:recipe_id>/",
        RedirectView.as_view(pattern_name="recipes:recipe_detail", permanent=False),
        name="recipe_sheet_edit",
    ),
    path(
        "wizard/",
        RedirectView.as_view(pattern_name="recipes:recipe_detail_new", permanent=False),
        name="recipe_wizard_new",
    ),
    path(
        "wizard/<int:recipe_id>/",
        RedirectView.as_view(pattern_name="recipes:recipe_detail", permanent=False),
        name="recipe_wizard_new_edit",
    ),
    # API endpoints
    path(
        "api/ingredients/",
        views.ingredient_autocomplete,
        name="api_ingredient_autocomplete",
    ),
    path(
        "api/ingredients/create/",
        views.ingredient_create,
        name="api_ingredient_create",
    ),
    path(
        "api/ingredients/voorstel/",
        views.ingredient_voorstel,
        name="api_ingredient_voorstel",
    ),
    path(
        "api/ingredients/list/",
        views.ingredient_list_api,
        name="api_ingredient_list",
    ),
    path(
        "api/ingredients/<int:ingredient_id>/update/",
        views.ingredient_update_api,
        name="api_ingredient_update",
    ),
    path(
        "api/ingredients/<int:ingredient_id>/detail/",
        views.ingredient_detail_api,
        name="api_ingredient_detail",
    ),
    path(
        "api/ingredients/<int:ingredient_id>/archive/",
        views.ingredient_archive_api,
        name="api_ingredient_archive",
    ),
    path(
        "api/ingredients/mark-allergen-free/",
        views.mark_allergen_free_api,
        name="api_mark_allergen_free",
    ),
    # Category API
    path(
        "api/categories/",
        views.category_list_api,
        name="api_category_list",
    ),
    path(
        "api/categories/<int:pk>/detail/",
        views.category_detail_api,
        name="api_category_detail",
    ),
    path(
        "api/categories/create/",
        views.category_create_api,
        name="api_category_create",
    ),
    path(
        "api/categories/<int:pk>/update/",
        views.category_update_api,
        name="api_category_update",
    ),
    path(
        "api/categories/<int:pk>/delete/",
        views.category_delete_api,
        name="api_category_delete",
    ),
    path(
        "api/autocomplete/",
        views.ingredient_or_recipe_autocomplete,
        name="api_autocomplete",
    ),
    path(
        "api/recipes/",
        views.recipe_search,
        name="api_recipe_search",
    ),
    path(
        "api/recipes/create/",
        views.recipe_create_api,
        name="api_recipe_create",
    ),
    path(
        "api/recipes/<int:recipe_id>/",
        views.recipe_detail_api,
        name="api_recipe_detail",
    ),
    path(
        "api/recipes/<int:recipe_id>/allergen-status/",
        views.recipe_allergen_status_api,
        name="api_recipe_allergen_status",
    ),
    path(
        "api/recipes/<int:recipe_id>/structure-update/",
        views.recipe_structure_update_api,
        name="api_recipe_structure_update",
    ),
    path(
        "api/recipes/<int:recipe_id>/production-update/",
        views.recipe_production_update_api,
        name="api_recipe_production_update",
    ),
    path(
        "api/recipes/<int:recipe_id>/opslaan/",
        views.recipe_opslaan_api,
        name="api_recipe_opslaan",
    ),
    # Rekenblad (ADR-0027): wat het scherm toont, gerekend door de server uit de opgeslagen vorm.
    path(
        "api/recipes/<int:recipe_id>/rekenblad/",
        views.recipe_rekenblad_api,
        name="api_recipe_rekenblad",
    ),
    path(
        "api/recipes/rekenblad/voorbeeld/",
        views.recipe_rekenblad_voorbeeld_nieuw_api,
        name="api_recipe_rekenblad_voorbeeld_nieuw",
    ),
    path(
        "api/recipes/<int:recipe_id>/rekenblad/voorbeeld/",
        views.recipe_rekenblad_voorbeeld_api,
        name="api_recipe_rekenblad_voorbeeld",
    ),
    # Receptversies en proeven (ADR-0023); 404 zolang Tenant.receptversies_aan uit staat.
    path("api/recipes/<int:recipe_id>/versies/", views.versies_api, name="api_recept_versies"),
    path(
        "api/recipes/<int:recipe_id>/versies/<int:versie_id>/",
        views.versie_api,
        name="api_recept_versie",
    ),
    path(
        "api/recipes/<int:recipe_id>/versies/<int:versie_id>/grammen/",
        views.versie_grammen_api,
        name="api_recept_versie_grammen",
    ),
    path("api/recipes/<int:recipe_id>/proeven/", views.proef_maken_api, name="api_proef_maken"),
    path(
        "api/recipes/<int:recipe_id>/proeven/<int:versie_id>/opslaan/",
        views.proef_opslaan_api,
        name="api_proef_opslaan",
    ),
    path(
        "api/recipes/<int:recipe_id>/proeven/<int:versie_id>/weggooien/",
        views.proef_weggooien_api,
        name="api_proef_weggooien",
    ),
    path(
        "api/recipes/<int:recipe_id>/proeven/<int:versie_id>/gevolgen/",
        views.proef_gevolgen_api,
        name="api_proef_gevolgen",
    ),
    path(
        "api/recipes/<int:recipe_id>/proeven/<int:versie_id>/in-gebruik/",
        views.proef_in_gebruik_api,
        name="api_proef_in_gebruik",
    ),
    path(
        "api/recipes/<int:recipe_id>/duplicate/",
        views.recipe_duplicate,
        name="api_recipe_duplicate",
    ),
    path(
        "api/recipes/<int:recipe_id>/variant-maken/",
        views.recipe_variant_maken_api,
        name="api_recipe_variant_maken",
    ),
    path(
        "api/recipes/<int:recipe_id>/archive/",
        views.recipe_archive_api,
        name="api_recipe_archive",
    ),
    path(
        "api/recipes/<int:recipe_id>/verwijder-leeg/",
        views.recipe_verwijder_leeg_api,
        name="api_recipe_verwijder_leeg",
    ),
    path(
        "api/recipes/<int:recipe_id>/sync-all-products/",
        views.recipe_sync_all_products,
        name="api_recipe_sync_all_products",
    ),
    path(
        "api/recipes/<int:recipe_id>/eenheden/",
        views.recipe_eenheden_api,
        name="api_recipe_eenheden",
    ),
    path(
        "api/recipes/<int:recipe_id>/category/",
        views.recipe_change_category,
        name="api_recipe_change_category",
    ),
    path(
        "api/recipes/<int:recipe_id>/gewicht-keuze/",
        views.recipe_gewicht_keuze_api,
        name="api_recipe_gewicht_keuze",
    ),
    path(
        "api/recipes/<int:recipe_id>/usage/",
        views.recipe_usage,
        name="api_recipe_usage",
    ),
    path(
        "api/recipes/<int:recipe_id>/link-basisdeeg/",
        views.recipe_link_basisdeeg,
        name="api_recipe_link_basisdeeg",
    ),
    path(
        "api/recipes/<int:recipe_id>/ontkoppel-basisdeeg/",
        views.recipe_ontkoppel_basisdeeg,
        name="api_recipe_ontkoppel_basisdeeg",
    ),
    path(
        "api/example/",
        views.example_recipe,
        name="api_example_recipe",
    ),
    path(
        "api/calculate/<int:recipe_id>/",
        views.recipe_calculate_by_id,
        name="api_recipe_calculate_by_id",
    ),
]
