"""
Regression tests for nested voorbereiding calculation (database path).

The payload cases (ref-row without percentage, basisdeeg wrapper payloads) tested the
screen's own calculate payload; that path is gone (COMMIT_15, PLAN_RECEPT_EEN_REKENBRON).
What remains: the reconciliation invariant made == consumed over nested trees, and tenant
isolation of the tree.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from recipes.constants import ComponentRole, IngredientCategory
from recipes.models import Ingredient, Recipe
from recipes.services.recipe_calc import (
    get_all_nested_compositions,
    nested_compositions_for_display,
)
from recipes.services.recipe_create import (
    ComponentInput,
    IngredientInput,
    create_recipe,
    create_recipe_with_components,
)
from recipes.tests.stuk_van_het_recept import per_stuk

# Eigen ingrediënten per geneste laag: bloem 600 + water 300 = 900 g natuurlijk totaal.
_OWN_BLOEM = Decimal("600")
_OWN_WATER = Decimal("300")
_OWN_TOTAL = _OWN_BLOEM + _OWN_WATER
_BLOEM_NAME = "INV-Bloem"
_WATER_NAME = "INV-Water"
# Recept-eigen schaal: de root krijgt een final_weight die 10% boven het natuurlijke
# compositie-totaal ligt, zodat de engine elke component ×1,10 schaalt. Zonder die
# schaling (raw) zou "verbruikt" achterblijven op "gemaakt" - precies de bug.
_INTRINSIC_SCALE = Decimal("1.10")


def _ensure_invariant_ingredients(tenant: Tenant) -> None:
    """Maak de twee gedeelde ingrediënten aan voor `tenant` (idempotent)."""
    Ingredient.objects.get_or_create(
        tenant=tenant, name=_BLOEM_NAME, defaults={"category": IngredientCategory.BLOEM}
    )
    Ingredient.objects.get_or_create(
        tenant=tenant, name=_WATER_NAME, defaults={"category": IngredientCategory.VLOEISTOF}
    )


def _own_ingredients() -> list[IngredientInput]:
    return [
        IngredientInput(
            ingredient_name=_BLOEM_NAME,
            amount_grams=_OWN_BLOEM,
            is_flour=True,
            display_order=0,
        ),
        IngredientInput(
            ingredient_name=_WATER_NAME,
            amount_grams=_OWN_WATER,
            is_flour=False,
            display_order=1,
        ),
    ]


def _build_linear_nested(
    tenant: Tenant, *, nested_levels: int, prefix: str
) -> tuple[Recipe, Decimal]:
    """Bouw een lineair geneste recept-keten, diepste-eerst.

    ``nested_levels=2`` → hoofd → N1 → N2 (twee geneste niveaus, à la
    Pain aux Germe: hoofdrecept → voordeeg → desem). Elke laag verbruikt het
    HELE kind (compositie-``amount_grams`` == natuurlijk totaal van het kind),
    zodat het natuurlijke totaal van de root de som is van alle eigen
    ingrediënten in de boom.

    Retourneert ``(root_recipe, natural_total_grams)``.
    """
    _ensure_invariant_ingredients(tenant)

    # Diepste blad eerst (geen componenten). final_weight van geneste nodes doet
    # niet ter zake: de engine leidt hun doel af uit de parent (amount_grams ×
    # parent-schaal), niet uit hun eigen final_weight.
    current = create_recipe(
        tenant=tenant,
        name=f"{prefix}-N{nested_levels}",
        final_weight=_OWN_TOTAL,
        production_loss=Decimal("0"),
        bake_loss=Decimal("0"),
        ingredients=_own_ingredients(),
    )
    current_natural = _OWN_TOTAL

    # Wikkel omhoog door de resterende niveaus; level 0 = de root (hoofddeeg).
    for level in range(nested_levels - 1, -1, -1):
        is_root = level == 0
        name = f"{prefix}-Hoofd" if is_root else f"{prefix}-N{level}"
        parent_natural = _OWN_TOTAL + current_natural
        # Alleen de ROOT-final_weight stuurt de globale schaal; zet 'm 10% boven
        # het natuurlijke totaal zodat de engine ×1,10 schaalt (raw != gemaakt).
        final_weight = parent_natural * _INTRINSIC_SCALE if is_root else parent_natural
        parent = create_recipe_with_components(
            tenant=tenant,
            name=name,
            final_weight=final_weight,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
            ingredients=_own_ingredients(),
            components=[
                ComponentInput(
                    child_recipe_id=current.id,
                    role=ComponentRole.VOORBEREIDING,
                    amount_grams=current_natural,
                    display_order=0,
                ),
            ],
        )
        current = parent
        current_natural = parent_natural

    return current, current_natural


class NestedReconciliationInvariantTests(MadeFlowTestCase):
    """Invariant: het door de engine GEMAAKTE (geschaalde) totaal van een geneste
    component is gelijk aan wat z'n parent ervan VERBRUIKT — op elke diepte.

    De reken-regel: het hele voordeeg gaat in het deeg dat het gebruikt, dus
    gemaakt-gewicht == verbruikt-gewicht. De detail-API schond dat: de reken-engine
    schaalt elke component naar het eindgewicht, maar de oude bron leverde de RAUWE,
    ongeschaalde compositie-grammen. Op een geschaald recept liepen die twee
    systematisch uiteen (de ~0,916-factor uit Pain aux Germe), compoundend dieper.

    C2 lost dit op door `nested_compositions_for_display` de grammen rechtstreeks
    uit de engine te laten halen (engine is leidend, één bron van waarheid). Deze
    test pint de invariant vast op 2-, 3- EN 4-niveau-recepten en bewaakt dat de
    detailpagina de engine-bron blijft gebruiken (regressie naar raw = rood).
    Zie `docs/plans/PLAN_RECEPT_CALC_NESTING.md`.
    """

    def _assert_made_equals_consumed(self, root: Recipe) -> None:
        """Eis per geneste component: wat de detailpagina TOONT (verbruikt, via de
        engine-bron `nested_compositions_for_display`) == wat de engine MAAKT
        (gemaakt, via dezelfde canonieke calc), cent-exact, op elke diepte."""
        result = per_stuk(root, quantity=1)
        made_by_id: dict[int, Decimal] = {
            comp.recipe_id: sum((ir.grams for ir in comp.ingredients), Decimal("0"))
            for comp in result.components
        }

        # Niet-vacuous: de fixture moet écht schalen. Zonder schaling (raw == engine)
        # zou de test ook groen zijn met een kapotte helper en niets bewijzen.
        raw_by_id: dict[int, Decimal] = {
            info.recipe_id: sum(
                (Decimal(str(ing["amount_grams"])) for ing in info.ingredients), Decimal("0")
            )
            for info in get_all_nested_compositions(root.id)
        }

        nested = nested_compositions_for_display(root)
        self.assertTrue(nested, "geen geneste componenten gevonden - test oefent niets")
        self.assertTrue(
            any(raw_by_id.get(info.recipe_id) != made_by_id.get(info.recipe_id) for info in nested),
            "fixture schaalt niet (raw == engine) - test bewijst niets",
        )

        cents = Decimal("0.01")
        for info in nested:
            consumed = sum(
                (Decimal(str(ing["amount_grams"])) for ing in info.ingredients),
                Decimal("0"),
            )
            self.assertIn(
                info.recipe_id,
                made_by_id,
                f"geneste component {info.recipe_name!r} ontbreekt in het calc-resultaat",
            )
            gemaakt = made_by_id[info.recipe_id].quantize(cents, rounding=ROUND_HALF_UP)
            verbruikt = consumed.quantize(cents, rounding=ROUND_HALF_UP)
            self.assertEqual(
                gemaakt,
                verbruikt,
                msg=(
                    f"reconciliatie-invariant geschonden voor {info.recipe_name!r} "
                    f"(diepte {info.depth}): de engine maakt {gemaakt} g, maar de "
                    f"detailpagina toont {verbruikt} g verbruikt. Het hele voordeeg "
                    f"hoort in het deeg te gaan: gemaakt moet verbruikt zijn."
                ),
            )

    def test_invariant_made_equals_consumed_2_deep(self) -> None:
        """2-niveau (hoofd → voordeeg → desem): gemaakt == verbruikt op elke diepte."""
        root, _ = _build_linear_nested(self.tenant, nested_levels=2, prefix="INV2")
        self._assert_made_equals_consumed(root)

    def test_invariant_made_equals_consumed_3_deep(self) -> None:
        """3-niveau: gemaakt == verbruikt op elke diepte (schaling compoundt)."""
        root, _ = _build_linear_nested(self.tenant, nested_levels=3, prefix="INV3")
        self._assert_made_equals_consumed(root)

    def test_invariant_made_equals_consumed_4_deep(self) -> None:
        """4-niveau: gemaakt == verbruikt op elke diepte (binnen max_depth=5)."""
        root, _ = _build_linear_nested(self.tenant, nested_levels=4, prefix="INV4")
        self._assert_made_equals_consumed(root)

    def test_via_label_is_immediate_parent(self) -> None:
        """De 'via X'-badge wijst naar de DIRECTE ouder op elke diepte, niet naar
        de bovenste tussenstap. Regressie: bij depth > 1 toonde de helper de
        depth-0-naam (N4 zei 'via N1' i.p.v. 'via N3')."""
        root, _ = _build_linear_nested(self.tenant, nested_levels=4, prefix="VIA")
        via_by_name = {info.recipe_name: info.via for info in get_all_nested_compositions(root.id)}
        # Keten: Hoofd -> N1 -> N2 -> N3 -> N4
        self.assertIsNone(via_by_name["VIA-N1"], "N1 is direct kind -> geen via")
        self.assertEqual(via_by_name["VIA-N2"], "VIA-N1")
        self.assertEqual(via_by_name["VIA-N3"], "VIA-N2")
        self.assertEqual(via_by_name["VIA-N4"], "VIA-N3")


class NestedCompositionTenantIsolationTests(TwoTenantTestCase):
    """Misbruik-scenario: een component van een ANDERE tenant mag nooit in de
    geneste boom opduiken, ook niet bij gelijke recept-namen.

    `get_all_nested_compositions` traverseert op `parent_recipe_id`; deze test
    bewijst dat de boom tenant-zuiver blijft (id-gebaseerd, niet naam-gebaseerd).
    """

    def test_other_tenant_recipe_never_in_tree(self) -> None:
        own_root, _ = _build_linear_nested(self.tenant, nested_levels=2, prefix="ISO")
        # Tweede tenant met EXACT dezelfde recept-namen als lokvogel.
        other_root, _ = _build_linear_nested(self.other_tenant, nested_levels=2, prefix="ISO")

        own_ids = {info.recipe_id for info in get_all_nested_compositions(own_root.id)}
        self.assertTrue(own_ids, "eigen boom is leeg — test oefent niets")

        # Elke gevonden id hoort bij de eigen tenant.
        self.assertEqual(
            Recipe.objects.filter(id__in=own_ids, tenant=self.tenant).count(),
            len(own_ids),
            "geneste boom bevat recepten buiten de eigen tenant",
        )

        # En geen enkele id van de andere tenant lekt in.
        other_ids = {info.recipe_id for info in get_all_nested_compositions(other_root.id)}
        self.assertTrue(other_ids, "andere-tenant-boom is leeg — lokvogel werkt niet")
        self.assertFalse(
            own_ids & other_ids,
            "id van de andere tenant lekte in de eigen geneste boom",
        )
