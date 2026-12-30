# Voorraad via maak-artikel

## Wat

Een maak-artikel is een recept met een geschatte voorraad. Het systeem rekent
(gemaakt min verkocht/verbruikt), de bakker corrigeert alleen als het opvalt, en
het verschil omlaag wordt automatisch als derving geboekt. Product en zelfgemaakt
halffabricaat zijn hetzelfde soort ding, met twee uitgangen: verkoop (per stuk)
of verbruik (per gram).

Dit is de basis-laag (Fase A1): de velden op het recept, additief en default uit.
Er hangt nog geen schatting, correctie of UI aan (die komen in latere commits).

## Waarom

Bakkers willen zien hoeveel er nog van iets ligt zonder dat iemand voorraad hoeft
bij te houden. Zie het plan voor de volledige redenering en het reken-principe
(voorraad als lopend saldo, NU = vandaag, projectie over echte kalendertijd).

## Waar de code leeft

- **Velden op `Recipe`** (`recipes/models.py`, rond `class Recipe`):
  - `houd_voorraad` (`BooleanField`, default `False`) - opt-in per recept.
  - `uitgang` (`CharField`, choices verkoop/verbruik, default verkoop).
  - `voorraad_eenheid` (`CharField`, choices stuks/gram, default stuks).
- **Choices** in `recipes/constants.py`: `Uitgang`, `VoorraadEenheid`.
- **Invariant** in `Recipe.clean()`: `uitgang=verbruik` met `voorraad_eenheid=stuks`
  wordt geweigerd (`ValidationError`). Verbruik telt altijd in gram.
- **Migratie**: `recipes/migrations/0033_recipe_houd_voorraad_recipe_uitgang_and_more.py`
  (puur additief, geen wijziging aan bestaande velden).
- **Tenant-opt-in** `voorraad_actief` (`core/models/tenant.py`), toggle op de
  recepturen-settings-tab (`RecepturenForm` + `production/views_settings.py`).
- **Per-recept-opt-in UI** in het recept-detail-scherm: zijpaneel-kaart
  `templates/recipes/detail/_side_voorraad.html` (toggle "Voorraad bijhouden" +
  uitgang verkoop/verbruik). Opslag via het bestaande production-update-pad:
  `RecipeProductionUpdateSerializer` (leidt `voorraad_eenheid` af uit `uitgang`,
  zodat de invariant nooit botst) + `update_recipe_production` (persisteert de 3
  velden, roept `recipe.clean()` als fail-closed vangnet). Alpine: `houdVoorraad`/
  `uitgang`-state in `static/js/sheets/recipe-detail/`, geseed uit `recipe_detail_api`.
- **Schatting** `production/services/stock_estimate.py`:
  `bereken_voorraad_saldo` (saldo per venster), `geschatte_stand_op` (ijkpunt-chaining),
  `bulk_nu_stand` (alle matrix-rijen in begrensde queries), `boek_voorraad_correctie`
  (correctie + derving/bijgemaakt), `bereken_dag_projectie` (per-dag lopend saldo +
  tekort-vlag, over echte kalendertijd).
- **Gedeelde telkern** `_beweging_voor_producten` (inleg en geclaimde stuks apart,
  twee aggregate-queries) en `bulk_voorraad_delen` (ijkpunt-chaining in bulk, met
  `statuses` en `tot` als parameters). De matrix vraagt hier "wat ligt er nu"
  (`REVENUE_STATUSES`, venster tot vandaag); een tweede vrager mag alleen aan die
  knoppen draaien, nooit een eigen telling ernaast zetten.
- **Unified pool** (kern-model): EEN voorraadpot per verkoop-maak-artikel. De bakker
  vult 'm met `StockProduction`; ALLE verkoopkanalen (webshop, afhaal, bezorging, kassa)
  putten eruit. Saldo = StockProduction min alle REVENUE-orderregels. Dit maakt de
  tekort-projectie zinvol (vraag kan de pot onder nul duwen).
- **Projectie** (`bereken_dag_projectie` per product, `bulk_dag_projectie` voor alle
  matrix-rijen in begrensde queries): NU=vandaag is de enige echte stand; elke latere
  dag is een projectie vooruit (start + productie - verkoop), cumulatief over echte
  kalendertijd. Reken-venster != toon-venster: een losse-dag-selectie geeft hetzelfde
  getal als de volle week. Toekomstige kassa telt niet als verkoop.
- **Correctie-model** `StockCorrection` (`production/models.py`) + endpoint
  `production:save_voorraad_correctie` (Form `VoorraadCorrectieForm`).
- **Tweede poort: het ingekochte artikel.** Sinds `Product.houd_voorraad`
  (`products/models/product.py`, default `False`, migratie
  `products/migrations/0060_product_houd_voorraad.py`) kan ook een artikel ZONDER
  recept voorraad bijhouden, bijvoorbeeld een broodmes. Meedoen kan dus langs twee
  poorten: de recept-opt-in (`Recipe.houd_voorraad` + `uitgang=verkoop`) OF de
  product-opt-in. Beide poorten leven op EEN plek: `houdt_voorraad_bij(product)` en
  zijn set-spiegel `_voorraad_product_ids(tenant)` in `stock_estimate.py`; de gate in
  `boek_voorraad_correctie` en de queryset in `VoorraadCorrectieForm` volgen die.
  `StockCorrection.recipe` is daarvoor nullable geworden
  (`production/migrations/0008_alter_stockcorrection_recipe.py`): een artikel zonder
  recept heeft geen snapshot om te bewaren.
- **Matrix-UI** (`templates/production/matrix_v2.html` naam-cel + `static/js/production-matrix.js`
  + `static/css/backoffice/matrix.css` `.pm-stock-chip`): chip met de nu-stand achter de
  naam. **Klik = uitklap** (`toggleVoorraadUitklap`, chevron draait) die het per-dag-verloop
  toont; de tekort-dag krijgt de cap-cel-stijl (border+fill `--color-warning`). Een tekort
  deze week zet een `!`-marker naast de chip (zelfde vorm als `.orders-chip.is-remark` in de
  orderlijst), die zichtbaar blijft ook dichtgeklapt. **Correctie** zit in de uitklap
  ("Huidige voorraad {n} · corrigeren", `startVoorraadCorrectie`/`saveVoorraadCorrectie`,
  toast "{n} als derving geboekt"). UI-ankers: `docs/mockups/voorraad-chip-correctie-commit6.html`
  (chip) + `docs/mockups/voorraad-uitklap-combi.html` (uitklap/verloop).

## Hoe testen

- `recipes/tests/test_voorraad_model.py` - model-velden + verbruik-in-gram-invariant + tenant-scoping.
- `production/tests/test_services_stock_estimate.py` - nu-stand/saldo (unified pool: alle verkoop telt af) + bulk-snapshot (query-count).
- `production/tests/test_services_voorraad_correctie.py` - correctie-service (derving/bijgemaakt/geen, ijkpunt, fail-closed) + Form + view.
- `production/tests/test_services_dag_projectie.py` - per-dag-projectie (reken-venster != toon-venster, tekort-vlag, walk-in-niet-dubbel) + bulk.

```
DJANGO_SETTINGS_MODULE=bakery_backoffice.settings.test \
  python manage.py test recipes.tests.test_voorraad_model \
    production.tests.test_services_stock_estimate \
    production.tests.test_services_voorraad_correctie \
    production.tests.test_services_dag_projectie
```

## Gotchas

- **Weigeren, niet stil corrigeren**: het model weigert de tegenstrijdige combi
  (verbruik + stuks) fail-closed. De latere Form (Fase A3) moet zelf gram invullen
  zodra de bakker verbruik kiest, zodat de bakker die fout nooit ziet
  (twee-lagen-regel: nette voordeur + fail-closed vangnet).
- **`clean()` draait niet vanzelf bij `save()`**: de invariant vangt callers die de
  voordeur overslaan alleen als er ergens `full_clean()` wordt aangeroepen (Form doet
  dat). Dit is bewust een vangnet, niet de primaire validatie.
- **Default uit**: `houd_voorraad=False` voorkomt dat elke bakker getallen krijgt die
  niemand bijhoudt (ruis-risico uit het plan). Dat geldt voor beide poorten: de
  product-vlag staat ook op `False`, dus bestaande maak-artikelen gedragen zich
  precies als voorheen.
- **Derving gaat voortaan over meer dan bakwaren**: `derving_per_product`
  (`kassa/services/derving.py`) groepeert op product, niet op recept. Een neerwaartse
  correctie op een ingekocht artikel telt daardoor gewoon mee in het dervingcijfer.
  Bewuste keuze, geen bug: wat er fysiek weg is, is weg.
- **Pre-correctie-getallen**: zonder correctie-ijkpunt telt de nu-stand een begrensde
  1-jaar-terugblik op (kan een groot getal geven); zodra de bakker één keer telt,
  ankert het. Venster-verfijning is later werk.
- **Verloop-cellen zijn een page-load-snapshot**: de uitklap-cijfers verversen niet
  live na een inline-correctie (de chip wel); ze kloppen weer na een herlaad.
- **Unified-pool-aanname**: alle verkoop (webshop/afhaal/bezorging/kassa) put uit één
  pot; de bakker vult met `StockProduction`. Nog niet met echte bakkerij-data getoetst
  (te valideren op de feature-server).

## Verwijzingen

- Plan: `docs/plans/PLAN_VOORRAAD_MAAK_ARTIKEL.md`
- UI-ankers (mockups): `docs/mockups/voorraad-uitklap-combi.html`, `docs/mockups/voorraad-chip-correctie-commit6.html`
- Commit-specs: `docs/commitplan/VOORRAAD_MAAK_ARTIKEL/`
- Grondstof-scheiding (geen dubbeltelling): `docs/features/skal-traceerbaarheid.md`
- De verkoopmuur op ingekochte artikelen (de tweede poort, plus de cap-laag die
  eraan hangt): `docs/features/voorraad-ingekochte-artikelen.md`
