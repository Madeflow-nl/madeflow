# production

Productie-planning module: bakker plant per dag welke producten gemaakt worden (bestellingen + voorraad), past stock-aantallen aan, en print 3 PDF-stromen voor de werkvloer (productielijst, bereidingsoverzicht, bestellingenoverzicht).

## Twee data-stromen: ProductionContext en PreparationContext

De module bouwt twee complementaire datastructuren bovenop dezelfde calc-resultaten:

- **`ProductionContext`** (`get_production_context`): per-product, per-dag aantallen + categorieën + dag/totaal-aggregaties. Voedt de matrix-view, dag-API, productie-PDF, productielijst en bestellingenoverzicht.
- **`PreparationContext`** (`build_preparation_context`): per-component (basisdeegen, voorbereidingen, afwerkingen), met `ChildReference` voor cross-references tussen secties. Voedt het bereidingsoverzicht v2 (dagkaart + proceskaart) plus familie-groepering.

`compute_product_calc_results` roept `recipes.services.recipe_calc.calculate()` 1× per product aan; orchestrators delen het resultaat via `precomputed=` zodat de calc-engine niet dubbel draait. Zie `feature-doc bereidingsoverzicht-v2.md` Test_calculate_called_once_per_product voor de regressie-test.

## Waar de code leeft

**URL-configuratie** (`production/urls.py`): 10 routes onder `app_name="production"`.

**Models** (`production/models.py`):
- `StockProduction` — bakker-overschot per product per dag (additief op orders).
- `ProductionBatch` — historisch, niet meer actief uitgebreid.
- `StockCorrection` - ijkpunt-correctie op de geschatte voorraad van een maak-artikel (voorraad Fase A): per product + recept-snapshot, geschatte vs gecorrigeerde stand, verschil, richting (derving/bijgemaakt/geen). Voedt het latere derving-cijfer.

**Views** (`production/views.py`, 610r):
- `production_matrix` (GET `/production/`) — interactieve matrix per week/dag met stock-bewerken.
- `save_stock_production` (POST `/production/stock/save/`) — AJAX stock update.
- `save_voorraad_correctie` (POST `/production/voorraad/correctie/`) - voorraad-correctie via `VoorraadCorrectieForm` (twee lagen: nette 400 + fail-closed service); boekt derving/bijgemaakt.
- `copy_stock_production_view` (POST `/production/copy-stock/`) — stock van andere dag overnemen.
- `recent_stock_dates` (GET `/production/recent-stock-dates/`) — JSON.
- `dag_api_view` (GET `/production/api/dag/<date>/`) — JSON dagdata voor frontend.
- 3 PDF-endpoints (zie sectie hieronder).

**Settings tabs** (`production/views_settings.py`): `PrintSettingsView` (pakbon-config), `RecepturenSettingsView` (default loss + input mode). Erven van `core.views_settings_base.SettingsTabView`.

**Forms** (`production/forms.py`): `PrintForm`, `RecepturenForm` voor de twee settings-tabs (Tier 2.6 forms-migratie).

**Services** (`production/services/`):
- `_production.py` — `get_order_quantities`, `get_stock_quantities`, `get_combined_overview`, `get_production_context`, `copy_stock_production`. Re-exporteert via `services/__init__.py`.
- `stock_estimate.py` - voorraad-schatting voor maak-artikelen (Fase A, alleen als `tenant.voorraad_actief`). **Unified pool**: saldo = winkelvoorraad (`StockProduction`) min alle REVENUE-verkoop (webshop/afhaal/bezorging/kassa). `bereken_voorraad_saldo` (saldo per venster), `geschatte_stand_op` (absolute nu-stand via ijkpunt-chaining op `StockCorrection`), `bulk_nu_stand` (alle matrix-rijen, begrensde queries), `boek_voorraad_correctie` (correctie + derving/bijgemaakt, `log_activity`), `bereken_dag_projectie`/`bulk_dag_projectie` (per-dag lopend saldo + tekort, over echte kalendertijd). **Boekt nooit grondstofverbruik**, dat blijft de massabalans (recept-explosie), zie `docs/features/skal-traceerbaarheid.md`. Detail: `docs/features/voorraad-maak-artikel.md`.
- `preparation.py` — `build_preparation_context`, `compute_product_calc_results`, `_sort_preparation_sections` (depth desc, prep_time desc, alfabetisch).
- `family_grouping.py` — `group_families(prep_ctx, tenant)` voor bereiding v2: producten met gedeelde basisdeeg landen in één familie, wrapper-recepten gemerged via `_merge_wrapper_sections`.
- `dagkaart_context.py` — `build_dagkaart_context(production_ctx, preparation_ctx, families, tenant)` voor bereiding v2 dagkaart: ingredient-totalen per categorie + breakdown per familie + procesvolgorde geclusterd per type.

**Recipe-integration** (`production/recipe_integration.py`): `enrich_context_with_recipes(production_ctx, tenant, *, precomputed=None)` koppelt `ProductionContext` aan recipes calc-engine en aggregeert ingredient-totalen per categorie (voor productie-PDF).

**PDFs** (`production/pdfs/`) — 3 stromen, elk met eigen entrypoint en eigen view-route:

| Module | Entrypoint | URL | Rol |
|---|---|---|---|
| `bereiding_v2.py` + `_dagkaart.py` + `_proceskaart.py` | `generate_bereidingsoverzicht_pdf(ctx, tenant, *, date_from, date_to)` | `/production/bereidingsoverzicht/pdf/` | Werkorder voor de bakker: dagkaart (portrait, productie-overzicht + card-grid afweeglijst) + proceskaart (landscape, families naast elkaar met vaste kolommen). Premium PJS-stijl, factuur/pakbon-DNA. |
| `productielijst_pdf.py` | `generate_productielijst_pdf(ctx, tenant)` | `/production/productielijst/pdf/` | Productielijst: per dag Besteld, Los (winkelvoorraad) en Totaal per product; staand t/m 3 dagen, daarboven liggend met 5 dagen per vel. |
| `order_matrix.py` | `build_order_matrix_pdf_response(matrix, date_from, date_to, tenant=...)` | `/production/bestellingenoverzicht/pdf/` | Bestellingenoverzicht per klant (afhaal-tijd × producten). |

`bereiding_v2_rows.py` bevat shared style-tokens (`section_colors`, `section_style_cmds`, `compact_weight`, `fmt_weight`) die proceskaart en dagkaart delen.

**Dataclasses** (`production/dataclasses.py`):
- Productie-stroom: `TotalData`, `DayQuantities`, `ProductData`, `CategoryData`, `ProductionContext`, `ProductionWarning`, `IngredientData`, `RecipeProductData`, `ProductionRecipeData`, `CopyResult`.
- Bereiding-stroom: `PreparationProduct`, `ChildReference`, `PreparationSection`, `PreparationContext`.
- v2-stroom: `ProductFamily`, `FamilyProduct`, `FamilySection`, `FamilySectionIngredient`, `DagkaartContext`, `DagkaartProduct`, `DagkaartIngredient`, `DagkaartIngredientGroup`, `DagkaartIngredientBreakdown`, `DagkaartProcessStep`, `DagkaartProcessCluster`, `DagkaartSummary`.

**Tests** (`production/tests/`, 17 files):
- `_base.py` — `PreparationTestBase` (fixtures + helpers `_make_product`, `_make_ctx`, `_make_simple_recipe`, `_make_composed_recipe`).
- `test_preparation_context.py` — 8 klassen voor `build_preparation_context()` edge-cases (voorbereiding/afwerking, nesting, gedeeld sub-recept).
- `test_preparation_sorting.py` — pure sortering van `_sort_preparation_sections` (bare TestCase).
- `test_family_grouping.py` + `test_family_grouping_merge.py` — bereiding v2 familie-groepering en wrapper-merge.
- `test_bereiding_v2_pdf.py` + `test_bereiding_v2_proceskaart.py` + `test_bereiding_v2_view.py` — v2 dagkaart, proceskaart, view-endpoint.
- `test_matrix_v2.py` + `test_matrix_view.py` — productie-matrix.
- `test_dag_api.py`, `test_copy_stock.py`, `test_capacity_override.py`, `test_exclude_from_production.py`, `test_production.py`, `test_recipe_integration.py`, `test_services_multiday.py`, `test_ingredient_tenant_isolation.py`, `tests_tenant_isolation.py`.

## Hoe je het test

Snelle smoke:

```
python manage.py test production
```

Specifieke buckets:

```
python manage.py test production.tests.test_preparation_context        # build_preparation_context()
python manage.py test production.tests.test_family_grouping            # bereiding v2 families
python manage.py test production.tests.test_bereiding_v2_view          # /bereidingsoverzicht/pdf/ endpoint
python manage.py test production.tests.test_matrix_view                # /production/ matrix
```

Bredere check (na wijziging die andere apps raakt):

```
python manage.py test production tests.test_architecture
```

## Wat je hier niet moet doen

- **Niet** `calculate()` opnieuw aanroepen in een nieuwe orchestrator. Hergebruik `compute_product_calc_results` + `precomputed=` per `bereidingsoverzicht-v2.md`. Een parallelle pipeline divergeert bij calc-engine wijzigingen.
- **Niet** een nieuwe PDF in `production/pdfs/` boven 400 regels laten groeien (CLAUDE.md "Bestandsomvang"). Splits per laag (orchestrator vs. layout-tables vs. style-tokens) zoals `bereiding_v2.py` + `_dagkaart.py` + `_proceskaart.py` + `_rows.py` doen.
- **Niet** `request.POST.get()` of `request.GET.get()` toevoegen aan views. Per ADR-0002: Form (klassieke views) of DRF Serializer (API). `save_stock_production` parsst JSON-body op een endpoint die bewust geen Form heeft (AJAX state-update); voor nieuwe form-input een `production/forms.py` Form.
- **Niet** het oude `production/pdfs/preparation_pdf.py` reanimeren. Verwijderd in Tier 3.3.2 (commit 100114ae). v2 vervangt de bereidingsoverzicht-renderer volledig.
- **Niet** tenant-scoping vergeten: `StockProduction.objects.filter(...)` zonder tenant lekt cross-tenant data. Gebruik `for_tenant(tenant)` of expliciet `tenant=request.tenant`. `tests/tests_tenant_isolation.py` borgt dit voor de stock-flows.

## Sleutel-documenten elders

- PLAN_REBUILD_UITVOERING Tier 3.3 — rebuild-plan met commit-historie (3.3.0 t/m 3.3.3).
- PLAN_BEREIDINGSOVERZICHT_V2 — sub-plan met 4 commits voor de v2-renderer (familie-groepering, dagkaart, proceskaart, view-integratie).
- [feature-doc bereidingsoverzicht-v2](../docs/features/bereidingsoverzicht-v2.md) — wat het doet, waarom, waar de code leeft, hoe je het test, gotchas (wrapper-merge, basisdeeg-keten-diepte, calc-once regressietest).
- [ADR-0001](../docs/adr/0001-werkwijze-eerste-bijstelling.md) — 400-regel-budget voor nieuwe code.
- [ADR-0002](../docs/adr/0002-drf-serializer-als-form-equivalent.md) — Form versus Serializer.
- docs/plans/baselines/tier-3-3-production-pre.md — pre-cleanup test-counts en file-groottes voor regressie-vergelijking.
