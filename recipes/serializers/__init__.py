"""Re-exports all recipe serializers from the split package.

Per ADR-0002: DRF Serializers for all JSON endpoints. Views bind to
serializers, never access request.data / json.loads directly.

The monolithic serializers.py was split into this package when it exceeded
400 lines (COMMIT_0 wizard/sheet split). Bestaande imports werken ongewijzigd
via deze re-exports.
"""

from __future__ import annotations

from recipes.serializers.category_crud import (
    CategoryCreateSerializer,
    CategoryUpdateSerializer,
)
from recipes.serializers.ingredient_crud import (
    IngredientCreateSerializer,
    IngredientUpdateSerializer,
    IngredientVoorstelQuerySerializer,
    MarkAllergenFreeSerializer,
)
from recipes.serializers.recept_proef import (
    InGebruikSerializer,
    ProefMakenSerializer,
    ProefOpslaanSerializer,
    ProefVoorbeeldSerializer,
    VersieQuerySerializer,
)
from recipes.serializers.recipe_crud import (
    BasisdeegLinkSerializer,
    RecipeCategoryChangeSerializer,
    RecipeComponentInputSerializer,
    RecipeCreateSerializer,
    RecipeEenhedenSerializer,
    RecipeIngredientInputSerializer,
    RecipeOpslaanSerializer,
    RecipeProductionUpdateSerializer,
    RecipeStructureUpdateSerializer,
)
from recipes.serializers.wijziging import (
    ProefWijzigingenSerializer,
    ProefWijzigingenVoorbeeldSerializer,
    WijzigingenSerializer,
    WijzigingenVoorbeeldSerializer,
    WijzigingSerializer,
)

__all__ = [
    "BasisdeegLinkSerializer",
    "CategoryCreateSerializer",
    "CategoryUpdateSerializer",
    "IngredientCreateSerializer",
    "IngredientUpdateSerializer",
    "IngredientVoorstelQuerySerializer",
    "MarkAllergenFreeSerializer",
    "RecipeCategoryChangeSerializer",
    "RecipeComponentInputSerializer",
    "RecipeCreateSerializer",
    "RecipeEenhedenSerializer",
    "RecipeIngredientInputSerializer",
    "RecipeOpslaanSerializer",
    "InGebruikSerializer",
    "ProefMakenSerializer",
    "ProefOpslaanSerializer",
    "ProefVoorbeeldSerializer",
    "VersieQuerySerializer",
    "RecipeProductionUpdateSerializer",
    "RecipeStructureUpdateSerializer",
    "ProefWijzigingenSerializer",
    "ProefWijzigingenVoorbeeldSerializer",
    "WijzigingSerializer",
    "WijzigingenSerializer",
    "WijzigingenVoorbeeldSerializer",
]
