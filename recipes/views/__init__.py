"""Views for the recipes app."""

from recipes.views.category_api import (
    category_create_api,
    category_delete_api,
    category_detail_api,
    category_list_api,
    category_update_api,
)
from recipes.views.ingredient_crud import (
    ingredient_archive_api,
    ingredient_create,
    ingredient_update_api,
    mark_allergen_free_api,
)
from recipes.views.ingredient_read import (
    ingredient_autocomplete,
    ingredient_detail_api,
    ingredient_list_api,
    ingredient_or_recipe_autocomplete,
    ingredient_voorstel,
)
from recipes.views.list_detail import (
    ingredient_list_page,
    recipe_category_list_page,
    recipe_delete,
    recipe_list,
    recipe_restore,
)
from recipes.views.recept_proef_view import (
    proef_gevolgen_api,
    proef_in_gebruik_api,
    proef_maken_api,
    proef_opslaan_api,
    proef_weggooien_api,
    versie_api,
    versie_grammen_api,
    versies_api,
)
from recipes.views.recipe_archive_view import (
    recipe_archive_api,
    recipe_duplicate,
    recipe_variant_maken_api,
    recipe_verwijder_leeg_api,
)
from recipes.views.recipe_basisdeeg_view import (
    recipe_link_basisdeeg,
    recipe_ontkoppel_basisdeeg,
)
from recipes.views.recipe_calculate import (
    recipe_calculate_by_id,
)
from recipes.views.recipe_create_view import recipe_create_api
from recipes.views.recipe_detail_page import recipe_detail_page
from recipes.views.recipe_eenheid_view import recipe_eenheden_api
from recipes.views.recipe_gewicht_keuze_view import recipe_gewicht_keuze_api
from recipes.views.recipe_read import (
    example_recipe,
    recipe_allergen_status_api,
    recipe_detail_api,
    recipe_search,
    recipe_usage,
)
from recipes.views.recipe_rekenblad_view import (
    recipe_rekenblad_api,
    recipe_rekenblad_voorbeeld_api,
    recipe_rekenblad_voorbeeld_nieuw_api,
)
from recipes.views.recipe_sync import (
    recipe_change_category,
    recipe_sync_all_products,
)
from recipes.views.recipe_update_view import (
    recipe_opslaan_api,
    recipe_production_update_api,
    recipe_structure_update_api,
)

__all__ = [
    "category_create_api",
    "category_delete_api",
    "category_detail_api",
    "category_list_api",
    "category_update_api",
    "ingredient_archive_api",
    "ingredient_autocomplete",
    "ingredient_create",
    "ingredient_detail_api",
    "ingredient_list_api",
    "ingredient_or_recipe_autocomplete",
    "ingredient_voorstel",
    "ingredient_update_api",
    "mark_allergen_free_api",
    "recipe_category_list_page",
    "recipe_search",
    "recipe_usage",
    "recipe_allergen_status_api",
    "recipe_create_api",
    "recipe_detail_api",
    "recipe_detail_page",
    "recipe_archive_api",
    "recipe_verwijder_leeg_api",
    "recipe_calculate_by_id",
    "recipe_change_category",
    "recipe_eenheden_api",
    "recipe_duplicate",
    "recipe_variant_maken_api",
    "recipe_link_basisdeeg",
    "recipe_ontkoppel_basisdeeg",
    "recipe_opslaan_api",
    "recipe_production_update_api",
    "recipe_gewicht_keuze_api",
    "recipe_rekenblad_api",
    "recipe_rekenblad_voorbeeld_api",
    "recipe_rekenblad_voorbeeld_nieuw_api",
    "proef_gevolgen_api",
    "proef_in_gebruik_api",
    "proef_maken_api",
    "proef_opslaan_api",
    "proef_weggooien_api",
    "versie_api",
    "versie_grammen_api",
    "versies_api",
    "recipe_structure_update_api",
    "recipe_sync_all_products",
    "example_recipe",
    "ingredient_list_page",
    "recipe_list",
    "recipe_delete",
    "recipe_restore",
]
