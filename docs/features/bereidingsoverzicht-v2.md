# Bereidingsoverzicht v2

## Wat het doet
Genereert een liggend **werkvel**: alle receptfamilies en losse recepten van een periode op zo weinig mogelijk A4-vellen, zo groot mogelijk gezet. Producten die een basisdeeg delen (bijvoorbeeld Zondag, Masteluin, Liberte) staan als kolommen naast elkaar in een familietabel; losse recepten staan als smalle blokken ertussen. Bovenaan een compacte kop met de periode in het Nederlands en de kerncijfers, daaronder een totalenstrook met wat er in totaal afgewogen moet worden.

Producten die DIRECT hetzelfde recept delen (een deeg in meerdere vormen, bijvoorbeeld Pain Gris als brood, stokbrood en epi) groeperen tot een familie met kolom-per-product (alleen als meerdere producten naar hetzelfde recept wijzen; label = de receptnaam). Varianten (recipe_id=None, recept op het hoofdproduct) tellen hierbij mee via hun effectieve recept (parent), zodat 400/800/1500g-varianten van een product samen in het familieblok komen in plaats van los per maat.

De kolomkop per product toont aantal, eindgewicht en portiegewicht ("21 x 400g . port. 462g"): het deeggewicht per stuk stond eerder nergens op papier, terwijl dat het getal is waar de bakker aan de weegschaal op afgaat.

## Hele batches voor directe batchproducten

Het Bereidingsoverzicht gaat directe producten met een eigen recept in
`batch_invoer` plannen in hele batches. Het batchaantal volgt uitsluitend het
gevraagde aantal stuks en de opgeslagen opbrengst: `ceil(gevraagd /
default_quantity)`. Gewicht is bewust geen invoer voor die telling. Zo blijven
42 gevraagde stuks bij een batchgrootte van 42 precies 1 batch, ook wanneer het
afgeleide receptgewicht 142,86 g en het afgeronde productgewicht 143 g zijn.

Golden voorbeelden bij een batchgrootte van 42:

- 1 gevraagd = 1 batch, gepland aantal 42
- 42 gevraagd = 1 batch, gepland aantal 42
- 43 gevraagd = 2 batches, gepland aantal 84
- 84 gevraagd = 2 batches, gepland aantal 84

`production/services/batch_planning.py` bevat de DB-vrije integerplanner.
`production/services/batch_preparation.py` haalt de producten eenmaal op en
levert in een enkele calc-pass zowel resultaten als batchplannen. De batchmodus
voegt geen query of tweede calc-pass toe. `production/services/preparation.py`
delegeert zijn bestaande resultaatfunctie backward-compatible aan deze adapter.
`production/pdfs/bereiding_v2.py` kiest de batchmodus eenmaal en deelt dezelfde
resultaten met enrichment en preparation. `family_grouping.py` transporteert
gepland totaal, portie en batchaantal zonder herberekening. De werkvelcaption
leest het expliciete portiegewicht en voegt voor een geldig batchplan compact
`· 1 batch` of `· N batches` toe. Er staat geen geplande opbrengst of overschot
in de caption.

Alleen het Bereidingsoverzicht krijgt deze modus. Productielijst en
matrix blijven exact rekenen zoals nu. Gedeelde recepten, varianten en geneste
batchrecepten blijven eveneens buiten deze eerste scope en krijgen geen
batchafronding of batchlabel.

De preparation-context bewaart drie waarheden apart: `quantity` blijft de echte
vraag, het bestaande totale deeggewicht volgt het geplande aantal en
`portion_weight_g` deelt dat totaal door het geplande aantal. Bij 43 gevraagd en
84 gepland blijven dus 43 stuks zichtbaar, volgen de afweeggewichten 84 stuks en
blijft het portiegewicht het canonieke gewicht van één product. `batch_count` is
alleen gevuld als de calc-adapter een geldig direct batchplan leverde.

Render-check 2 september 2026: echte A4-PDF's voor 42 en 43 stuks zijn uit de
volledige production-context gerenderd naar respectievelijk
`/private/tmp/batch-renders/bereiding-42.pdf` en `bereiding-43.pdf`. Beide bleven
op één pagina; een bewust lange productnaam brak binnen de cel, de captions
toonden `1 batch` en `2 batches`, de gewichten gingen van 6,00 naar 12,0 kg en
het portiegewicht bleef 143 g. Smaak-akkoord eigenaar: ontvangen op 2 september
2026.

**Decimaalteken (proef Ruben 9 dec 2026, F5).** Gewichten op het werkvel (`format_weight`,
`compact_weight`) volgen het decimaalteken van de actieve taal via `recipe_calc.decimaal`: in het
Nederlands, Duits en Frans "162,2 kg" en "1,25kg", zoals het scherm; Engels houdt de punt.

## Waarom het bestaat
Het oorspronkelijke bereidingsoverzicht was een onleesbare monster-matrix met alle recepten in een tabel. Daarna kwam de splitsing in een dagkaart (wat) en een proceskaart per familie (hoe), maar die kostte voor een gewoon Korenschoof-weekend al drie vellen en voor een demoweek zeven. De bakker stond 's nachts met een stapel papier naast de mengkuip te bladeren, terwijl het portiegewicht dat hij nodig had er niet eens op stond.

Het werkvel voegt beide samen op zo weinig mogelijk vellen. De cijfers en de groepering zijn ongewijzigd; alleen de tekenlaag en de plaatsing veranderen. Vaste kolommen binnen een familie zorgen dat de structuur tussen dagen niet verschuift, zodat de bakker het patroon in zijn hoofd houdt. De positie van een familie op het vel verschuift wel als het assortiment verandert; dat is een bewuste ruil voor "zoveel mogelijk op een vel".

## Waar de code leeft
- `production/dataclasses.py` → datastructuren: `ProductFamily`, `FamilyProduct`, `FamilySection`, `FamilySectionIngredient` (de blokken) en `DagkaartContext`, `DagkaartSummary`, `DagkaartIngredient`, `DagkaartIngredientGroup` (de kop en de totalenstrook). De namen met `Dagkaart` erin zijn historisch: de dagkaart als losse pagina bestaat niet meer, de context wel.
- `production/services/family_grouping.py` → `group_families(prep_ctx, tenant)` groepeert producten per basisdeeg-recept bovenop een bestaande `PreparationContext`
- `production/services/dagkaart_context.py` → `build_dagkaart_context(production_ctx, preparation_ctx, families, tenant)` bouwt de flat DagkaartContext uit bestaande data (geen nieuwe DB-queries, geen calc-aanroepen). Procesvolgorde wordt geclusterd per type (Desems, Voordegen, Soakers, Kiemen, Levains, Mengsels, Hoofddegen, Afwerkingen) i.p.v. een lange platte lijst.
- `production/services/batch_preparation.py` → bouwt per product één `ProductCalculationBundle` met calc-resultaat en, alleen voor een geldig direct batchproduct, een integer-batchplan.
- `production/services/preparation.py` → houdt `compute_product_calc_results()` backward-compatible en laat `build_preparation_context()` de gedeelde calculation bundle lezen. De orchestrator deelt de resultaten met enrichment, zodat de calc-engine maximaal één keer per product draait.
- `production/services/preparation_index.py` → DB-vrije indexbouw over bestaande calc-resultaten: productkolommen, eerste recept-/kindvolgorde en Decimal-subtree-totalen. `production/tests/test_services_preparation_index.py` en `test_preparation_contract.py` bewaken ook duplicaten en objectidentiteit.
- `production/services/preparation_sections.py` → bouwt secties en selecteert/sorteert beide pagina’s. Afwerking met voorbereidingstijd deelt dezelfde sectie-instantie tussen pagina’s; dit bewaart de deduplicatie in familiegroepering. `production.tests.test_services_preparation_sections` test deze grens naast de bestaande PDF- en contexttests.
- **Verlies-cascade**: het productie- en bakverlies komt uit `resolve_recipe_loss(recipe)` (`recipes/services/recipe_calc.py`), de single source met de cascade recept-override → tenant-default → 0. Een recept zonder eigen instelling volgt zo de bakkerij-standaard (instellingen → Recepturen) i.p.v. stil op 0% te vallen. Dezelfde helper voedt `sourcing/services/trace.py` en `massabalans.py`, zodat verbruik en bereiding hetzelfde verlies hanteren.
- `production/pdfs/werkvel_packer.py` → `pack(items, usable_w, avail_h, gap)` verdeelt blokken met een bekende breedte en hoogte over vellen, stroken en rijen (first-fit decreasing). Kent alleen getallen: geen ReportLab, geen modellen, geen tenant. `to_flowables(pages, gap)` giet het resultaat in geneste tabellen.
- `production/pdfs/bereiding_v2_werkvel_styles.py` → de letterladder (8pt tot 5,5pt) als `Trede`-objecten met alle maten die eruit volgen, plus `build_styles(colors, trede)`. Kleuren komen uitsluitend uit `PDFColors`.
- `production/pdfs/bereiding_v2_werkvel.py` → `family_table` / `loose_table` (de blokken) en `generate_werkvel_pdf(dag_ctx, families, tenant) -> WerkvelResult` (de samenstelling met de ladder).
- `production/pdfs/bereiding_v2_werkvel_header.py` → de kop (`build_header`), de totalenstrook (`build_totals_strip`), `date_range_nl`, en `draw_continuation_header`: de smalle regel in de bovenmarge van vel twee en verder, met periode, bakkerij en volgnummer. Vel een draagt de volle kop, daaronder hoort de ruimte naar de recepten.
- `production/pdfs/bereiding_v2_rows.py` → `fmt_weight`, `compact_weight` en `CATEGORY_LABELS`.
- `production/pdfs/bereiding_v2.py` → `generate_bereidingsoverzicht_pdf(production_ctx, tenant, *, date_from, date_to)`, de orchestrator: draait de pijplijn en levert het werkvel
- `production/views.py::bereidingsoverzicht_pdf` → view die `generate_bereidingsoverzicht_pdf` aanroept en als `HttpResponse` streamt
- `production/tests/test_family_grouping.py` → tests voor familie-groepering en sectie-filtering
- `production/tests/test_bereiding_v2_pdf.py` → tests voor de context-builder
- `production/tests/test_bereiding_v2_rows.py` → de invarianten van een familieblok, los van welke renderer het tekent
- `production/tests/test_werkvel_packer.py` → unit-tests voor de packer, op kale getallen zonder database
- `production/tests/test_bereiding_v2_werkvel_styles.py` → ladder en kleurgebruik
- `production/tests/test_bereiding_v2_werkvel.py` → tabellen en de complete PDF
- `production/tests/test_pdf_datum_nl.py` → Nederlandse datum in de productielijst
- `production/tests/test_bereiding_v2_view.py` → integration tests voor de view (200 + geldige PDF)
- `production/tests/test_services_batch_planning.py` → integer-ceiling en fail-closed invoer zonder database
- `production/tests/test_services_batch_preparation.py` → directe scope, gewichtsafronding, tenant-isolatie, querybudget en één calc-pass
- `production/tests/test_services_batch_preparation_context.py` → echte vraag, gepland totaal en portiegewicht als afzonderlijke contextwaarden
- `production/tests/test_services_batch_family_propagation.py` → batchmetadata door family grouping tot en met de caption

## Hoe je het test
```
python manage.py test production
```

Test namen (COMMIT_1 - family grouping):
- `test_two_products_share_basisdeeg` - producten met gedeelde basisdeeg belanden in één familie
- `test_column_order_is_alphabetical_by_product_name` - kolomvolgorde is alfabetisch, ongeacht insertie-volgorde
- `test_product_without_basisdeeg_is_single_family` - losse recept wordt eenpersoons-familie
- `test_mix_of_loose_and_shared_families` - losse en gedeelde families co-existeren
- `test_section_without_family_data_is_skipped` - secties zonder data voor deze familie vallen weg
- `test_subtotal_per_product_matches_family_order` - lijsten in FamilySection volgen family-productvolgorde
- `test_other_tenant_basisdeeg_does_not_leak` - basisdeeg-koppelingen van andere tenants lekken niet

Test namen (rij-builder, de invarianten van een familieblok):
- `test_every_row_keeps_a_cell_per_product_even_when_empty` - vaste kolommen; een product zonder waarde houdt zijn plek
- `test_row_types_follow_section_refs_ingredients_subtotal_finish` - de volgorde binnen een sectie
- `test_preparation_points_up_and_finishing_points_down` - voorbereiding krijgt een pijl omhoog, afwerking omlaag
- `test_subtotal_totals_only_the_products_that_have_one` - het subtotaal telt geen lege kolommen mee

Test namen (packer):
- `test_two_narrow_items_share_a_sub_row_under_a_wide_item` - twee losse recepten naast elkaar onder een familie
- `test_first_fit_places_later_small_item_back_on_page_one` - een klein blok gaat terug naar vel 1 als daar ruimte is
- `test_item_taller_than_page_gets_own_page` - een reus krijgt een eigen vel, gemarkeerd als oversized
- `test_item_wider_than_usable_width_raises` - te breed is een fout, geen afgeknipte rand

Test namen (werkvel):
- `test_small_assortment_fits_on_one_page` - een klein assortiment past op een vel
- `test_ladder_picks_the_largest_size_that_fits` - dan hoeft het ook niet klein gezet te worden
- `test_oversized_family_gets_its_own_splittable_page` - 60 ingredienten geeft geen LayoutError
- `test_date_is_dutch` - de kop leest "29 t/m 30 augustus 2026"
- `test_family_wider_than_the_sheet_raises_instead_of_clipping` - de bekende grens

Test namen (view):
- `test_view_returns_200_and_pdf_content_type` - GET retourneert 200 + `application/pdf`
- `test_view_returns_at_least_one_page` - er komt een geldig werkvel uit
- `test_view_contains_the_werkvel_marker` - WERKVEL staat erop, DAGKAART en PROCESKAART niet meer
- `test_view_handles_period_today` - `?period=today` werkt

Lokale render-check (het snelste oog op de layout):
```
PYTHONPATH=$(pwd) python scripts/preview_bereiding.py
python -c "import pypdfium2 as p; d=p.PdfDocument('/tmp/bp/bereiding.pdf'); [pg.render(scale=1.5).to_pil().save(f'/tmp/bp/p{i+1}.png') for i,pg in enumerate(d)]"
```
Het script bouwt een assortiment van 17 producten (Zondag, Masteluin, Liberte en vier losse) in een testdatabase. Dat is voller dan een gewoon Korenschoof-weekend en levert twee vellen; het weekend van 29 en 30 augustus paste op een.

Handmatige verificatie:
1. Deploy feature-branch naar de feature-server (`make deploy-test`)
2. Log in als bakker en open `/production/bereidingsoverzicht/pdf/?period=custom&start_date=<za>&end_date=<zo>`
3. Controleer de kop (Nederlandse datum, logo), de totalenstrook en de families
4. Vergelijk met het render-anker `docs/mockups/…`
5. Print op A4 liggend en beoordeel de leesbaarheid aan de weegschaal

## Wat je hier niet moet doen
- **Niet** een `TableStyle` met `FONTSIZE` zonder `LEADING` schrijven. ReportLab houdt de regelafstand van kale tekstcellen op 12pt, ongeacht de lettergrootte; op 5,5pt zijn de rijen dan ruim twee keer zo hoog als nodig en zweven de cijfers boven hun regel.
- **Niet** `strftime("%B")` of `"%A"` gebruiken in tekst die op papier komt. Dat volgt de locale van de container, en die is op productie Engels. Gebruik `django.utils.formats.date_format`. Let op: dat geeft Nederlands zolang er geen `LocaleMiddleware` in `MIDDLEWARE` staat. Komt die er ooit, dan moet de PDF-render de taal expliciet activeren (`translation.override("nl")`).
- **Niet** de 12pt frame-padding van `SimpleDocTemplate` uit het hoogtebudget laten. Zonder die marge kiest de ladder een trede te groot en valt er stil een tweede vel; dat kostte in het prototype een ronde.
- **Niet** de story twee keer bouwen. Wat gemeten is moet ook gerenderd worden, anders drift de meting weg van het papier.
- **Niet** onder 5,5pt compact gaan. Dat is de vloer; een druk weekend wordt gewoon twee vellen.
- **Niet** een familie die breder is dan het vel stil afknippen. De packer gooit een `ValueError`, en dat blijft zo. Maar te breed op de ene trede is niet te breed op de volgende: de ladder vangt de fout op en schuift door naar smallere kolommen. Pas als de hele ladder op is gaat de fout omhoog. Dat is de echte grens, en die ligt op dertien producten in een familie; daarboven is een aparte ronde nodig waarin de kolommen over twee tabellen gesplitst worden.
- **Niet** een blok dat een eigen vel kreeg tellen als "past". De packer geeft een te hoog blok zijn eigen pagina, maar dat blok splitst daarna alsnog over twee vellen. `_fits_on_one_sheet` kijkt daarom ook naar de oversized-vlag; zonder die check kiest de ladder een te grote letter en krijgt de bakker onnodig twee vellen.
- **Niet** een hex-kleur in de werkvel-modules zetten, ook niet tijdelijk. Kleuren komen uit `PDFColors` (tenant-branding) plus zwart voor bodytekst; een test leest de bron en blokkeert het.
- **Niet** de knop in de backoffice hernoemen. De bakker klikt op "Bereidingsoverzicht"; alleen wat eruit komt is veranderd.
- **Niet** de `calculate()`-functie opnieuw aanroepen. De services hergroeperen bestaande `PreparationSection`-data en `ProductionContext.recipe_data`; een parallelle pipeline veroorzaakt divergentie bij calc-engine wijzigingen.
- **Niet** `build_preparation_context()` én `enrich_context_with_recipes()` achter elkaar aanroepen zonder `precomputed` te delen. Beide functies accepteren een `precomputed` dict zodat `calculate()` maximaal 1× per product draait. De orchestrator `generate_bereidingsoverzicht_pdf` demonstreert het patroon. Zie `test_calculate_called_once_per_product`.
- **Niet** `RecipeComposition.objects.filter(role='basisdeeg')` zonder `parent_recipe__tenant=tenant`. Zonder tenant-scoping lekken compositions van andere tenants in een multi-tenant query.
- **Niet** aannemen dat een recept ofwel "een basisdeeg HEEFT" ofwel "los is". Een recept kan óók zelf een basisdeeg-target zijn (bv. Zondag) EN als product verkocht worden (Zondagsbrood). `group_families` herkent deze case via `basis_targets` - producten met zo'n recept horen in de familie van het recept zelf, niet in een losse familie.
- **Niet** terug naar aggregatie "N losse recepten" in `_build_ingredient_groups`. Elke familie (multi én losse) krijgt nu eigen breakdown-regel zodat de baker ziet welk los recept welk aandeel heeft. Bij zeer veel losse families (>15) kan de breakdown per card te lang worden - dan is sortering op aflopend gewicht de leesbaarheidsknop, niet opnieuw aggregeren.
- **Niet** identieke child_refs als aparte regels naast elkaar laten verschijnen in het shared hoofddeeg-blok. Als twee wrapper-recepten beide naar hetzelfde sub-recept verwijzen (bv. Cereal én Stok Cereal beide naar `Cereal - Soaker`), dan `_merge_wrapper_sections` dedupe ze op `(label, role)` en telt de weights per product-kolom op. Één regel met totale hoeveelheid én per-product-verdeling. Zonder dedupe zag de baker twee regels `↑ Cereal - Soaker` met verschillende gewichten wat verwarrend was.
- **Niet** de werkvel-modules laten samenklonteren. Packer (getallen), styles (maten en kleuren), tabellen, kop en samenstelling staan bewust apart; de packer mag geen ReportLab-meting doen en de tabellen geen paginaformaat kennen.
- **Niet** `build_dagkaart_context` opschonen omdat het werkvel de breakdown per familie niet toont. Die berekening staat er bewust nog: de service is elders in gebruik en het opruimen ervan is een eigen afweging, geen bijvangst van een renderer-wissel.
- **Niet** wrapper-recepten (bv. Rozijnen, Lebrain, Germé) als aparte `hoofddeeg`-sectie laten verschijnen naast het basisdeeg. Per familie is er één shared hoofddeeg-blok (label = basisdeeg-recept); wrapper-ingredienten en wrapper-child_refs worden daarin gemerged via `_merge_wrapper_sections` in `family_grouping.py`. Producten die een wrapper-extra niet gebruiken krijgen None in die cel; dat is bewust zodat de baker visueel ziet welke extras bij welk product horen. Basisdeeg-refs (role='basisdeeg') worden bij het mergen uitgesloten om zelfverwijzing naar het shared blok te voorkomen.
- **Niet** de wrapper-filter in `build_preparation_context` versoepelen tot `not parent_children.get(recipe_id)`. Dat keert terug naar de bug waar wrappers met alleen een basisdeeg-koppeling (geen eigen ingredienten, geen voorbereiding/afwerking) als lege sectie op de productie-pagina verschenen. De juiste check is `not parent_nonbasisdeeg_children.get(recipe_id)`: alleen wrappers met composities die echt iets toevoegen aan het shared hoofddeeg-blok (Lebrain met Walnoten, niet Brood 1 met alleen Spelt Volkoren Deeg) blijven staan. Geverifieerd door `test_wrapper_section_filtered` in `recipes/tests/test_basisdeeg_production.py`.
- **Niet** `child_sample` in `preparation.py` pakken zonder filter op `parent_recipe_id`. Een recept kan als hoofdrecept én als compositie in dezelfde assortimentsdag voorkomen, waardoor de eerste entry in `recipe_index` de verkeerde role kan bevatten. Filter altijd op `comp.parent_recipe_id == recipe_id` voordat je de role overneemt; zo lekt geen role=None uit een andere calc-pass een basisdeeg-ref naar de merge binnen.
- Let op: keten-diepte basisdeeg is vandaag 1 (Zondag, Masteluin, Liberté hebben zelf geen basisdeeg). Directe `role='basisdeeg'` lookup volstaat. Als er diepere ketens verschijnen, moet `_collect_basisdeeg_map` recursief de root volgen - pas dan uitbreiden.
- Let op: de 'waarvan'-uitsplitsing per familie wordt nog wel berekend maar staat niet meer op papier. De totalenstrook toont alleen totalen; wie wil weten welke familie welk aandeel heeft, leest dat af in de Totaal-kolom van die familie zelf.
