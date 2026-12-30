# Voedingswaarden automatisch: NEVO op elk aanmaak-pad, fail-closed naar de webshop

**Status**: gebouwd (COMMIT_1 t/m COMMIT_5 van `docs/commitplan/voedingswaarden_automatisch/`,
30 aug 2026): fail-closed sync 20c68ad3b, aanmaak-helper b66cb5118, tabel + aliassen ab3136ea9,
`fill_nutrition`-command 905bb1c61. Alles in `feature-voedingswaarden`, nog niet gemerged en niet
gedeployed. Uitrol per tenant staat open (rood, de productowner).
**Plan**: `docs/plans/PLAN_VOEDINGSWAARDEN_AUTOMATISCH.md` - geen UI-anker, de tabel in de
webshop bestond al.

## Wat en waarom

De webshop toont per product een voedingswaardetabel zodra het gekoppelde recept die waarden
levert. Bij Korenschoof stond die tabel nooit aan: 0 van de 84 ingredienten had waarden, dus de
sync schreef `None` naar elk product.

De oorzaak was een bypass van de buitendeur. De NEVO-automaat
(`recipes/nutrition_data.py::suggest_nutrition_for_name`) hing alleen aan het kennisbank-endpoint.
Een ingredient dat via een recept ontstond ging langs drie andere paden, elk met een kale
`Ingredient.objects.get_or_create`, en kreeg dus niets. Vier paden voor hetzelfde, drie ervan
zonder auto-fill.

Bij het uitwerken kwam een tweede, ernstiger probleem boven. De rekenmotor telt een ingredient
zonder waarden mee als 0 en zet dan `is_complete=False`
(`recipes/services/calc/integrations.py::_compute_nutrition`), maar de product-sync keek daar niet
naar. Zolang alles leeg was viel dat niet op. Zodra een deel gevuld zou raken, zou de webshop een
tabel tonen die te laag is: fail-open op een etiket. Dat moest dicht voordat er ook maar een
ingredient gevuld werd, en daarom is het de eerste commit.

## Hoe het nu werkt

**Een aanmaak-helper.** De kennisbank, de drie recept-paden en de pakbon-review lopen door
`recipes/services/ingredient_crud.py` (`get_or_create_ingredient` voor de recept-paden,
`create_ingredient` eronder):

- Bestaat het ingredient al (hoofdletter-ongevoelig), dan komt het ongewijzigd terug. Wat de
  bakker zelf invulde is leidend en wordt nooit overschreven.
- Is het nieuw, dan vult `create_ingredient` categorie, allergeen-suggestie en NEVO-voeding, en
  schrijft het een `IngredientChangeLog`-regel.
- Geen match betekent lege velden, nooit een fout.
- Maakt een gelijktijdig verzoek hetzelfde ingredient net eerder aan, dan botst de INSERT op de
  unique-constraint `(tenant, name)`. Die INSERT staat in een savepoint en de botsing wordt
  opgevangen door het bestaande record te hergebruiken, zodat een dubbelklik op
  import-bevestigen niet de hele recept-save meesleept.

De tweede allergeen-implementatie in `recipe_create.py` is daarmee verdwenen; er is nog een pad.

**Vier lookups in de matcher, geen fuzzy.** `suggest_nutrition_for_name` probeert op volgorde: de
exacte naam, de genormaliseerde naam (spaties en leestekens weg), de expliciete alias-tabel
`NUTRITION_ALIASES`, en tot slot een enkelvoud/meervoud-regel op de uitgangen -pit, -noot en
-zaad. Elke stap is een exacte lookup. Bewust geen Levenshtein of substring-matching: dan zou
"walnootolie" op walnoten vallen, en een fout-positief op een etiket is erger dan geen tabel.

**Fail-closed op beide sync-paden.** `sync_products._build_nutrition` geeft `None` terug zodra
`is_complete` False is. Een recept waarvan een ingredient nog leeg is levert geen tabel bij de
klant, in plaats van een te lage. De sync-knop in het productformulier deed die controle niet: die
neemt de voedingswaarden nu alleen over als de tabel compleet is, en noemt anders in de dialoog
welke ingredienten nog leeg zijn (`static/js/products-form/dialogs.js`, het bijbehorende
`_sync_dialog.html`).

**Vullen achteraf.** `python manage.py fill_nutrition --tenant <slug> [--dry-run]` vult per
bakkerij de ingredienten waarvan alle 7 velden leeg zijn, en synct daarna de recepten die aan een
product hangen. Die sync is nodig omdat de veroudering naar `recipe.updated_at` kijkt en niet naar
ingredient-wijzigingen; zonder die stap blijft `energy_kj` op het product leeg.

Alleen producten met een `recipe_synced_at` worden gesynchroniseerd (`only_synced=True`). De sync
overschrijft namelijk ook `ingredients_text` en `allergens`; een product dat de bakker bewust
handmatig houdt, blijft daarmee ongemoeid. Elk geraakt product komt met naam in de rapportage,
zodat de dry-run laat zien wat er verandert.

## Uitrol per tenant

1. `make deploy-test`, daarna op de feature-server:
   `python manage.py fill_nutrition --tenant <slug> --dry-run`. De output noemt per ingredient
   `GEVULD`, `GEEN MATCH` of `OVERGESLAGEN (deels gevuld)`, met een samenvatting.
2. Regels nalopen: staat er iets bij dat de bakker anders zou invullen, dan eerst de alias-tabel
   aanvullen, niet het commando forceren.
3. Zonder `--dry-run` draaien. Het command is idempotent: een tweede run vult niets.
4. Webshop controleren: de tabel hoort zichtbaar te zijn bij een brood waarvan alle ingredienten
   gevuld zijn, en afwezig bij een brood met een ingredient zonder match. Dat tweede geval is het
   bewijs dat fail-closed werkt.
5. Daarna dezelfde stappen op productie (rood: eerst dry-run tonen, akkoord, dan vullen).

## Hoe je het test

```
python manage.py test recipes.tests.test_nutrition
python manage.py test recipes.tests.test_nutrition_sync
python manage.py test recipes.tests.test_services_ingredient_autofill
python manage.py test recipes.tests.test_fill_nutrition_command
python manage.py test recipes.tests.test_services_nevo_verversing
python manage.py test recipes.tests.test_allergen_parity
```

## Bekende grenzen

- **Benaderingen** (besluit van de productowner, 30 aug 2026). NEVO kent geen "gewelde rozijnen", "spelt
  (gekiemd)" of "panela". Die krijgen de dichtstbijzijnde regel als alias (rozijnen, speltmeel,
  rietsuiker). Gewelde rozijnen bevatten meer water en dus per 100 g minder energie; de afwijking
  valt binnen de EU-tolerantie van 20% en is beter dan geen tabel. De aliassen staan gemarkeerd in
  `nutrition_data.py`.
- **Bron: NEVO-online versie 2025/9.0, RIVM, Bilthoven** (sinds 15 nov 2026). Elk ingrediënt in
  `nutrition_data.py` noemt zijn NEVO-code en draagt de NEVO-waarden ongewijzigd; zout is natrium
  x 2,5 (EU 1169/2011). Wat NEVO niet kent (desems, vanillesuiker, bakpoeder) staat in
  `AANVULLINGEN`: eigen benadering, geen NEVO-gegeven. De voorwaarden van NEVO vragen een vaste
  vermelding bij berekende uitvoer; die staat onder de voedingstabel bij het recept en, als de
  waarden uit een recept komen (`voeding_uit_recept`), in de webshop.
- **Verversen.** De tabel van vóór 15 nov 2026 leek op NEVO maar was geen NEVO-versie.
  `fill_nutrition --tenant <slug> --ververs-nevo [--dry-run]` vervangt waarden die nog exact die
  oude standaard zijn (herkend aan een vingerafdruk in `recipes/services/nevo_verversing.py`) en
  synct daarna de producten. Wat de bakker zelf invulde, blijft staan.
- **Korte fruitnamen.** "cranberry", "vijgen" en "abrikozen" wijzen naar de gedroogde variant,
  omdat dat in een deeg de gebruikelijke vorm is. Gaat een tenant verse abrikozen verwerken, dan
  moet dat ingredient met de hand ingevuld worden.
- **Maalvorm-benaderingen.** "tarwemeel" wijst naar Volkorenmeel (de hele korrel gemalen; Tarwebloem
  is gezeefd en dus zetmeelrijker), "roggevlokken" naar Roggemeel en losse "kokos" naar Kokosrasp.
  Vlokken, meel en rasp van dezelfde grondstof verschillen in vorm, niet in samenstelling per 100 g.
  Kokosolie en kokosmelk vallen daar niet onder: die schrijft de bakker voluit en de eerste heeft
  een eigen regel.
- **Wat geen match heeft blijft leeg** en staat in de "aandacht"-telling van de kennisbank
  (`recipes/views/list_detail.py`). Dat is de plek om te zien wat de automaat niet vond.
- **Het vijfde aanmaakpad is inmiddels aangesloten.** De pakbon-review
  (`sourcing/services/nieuw_ingredient.py`) maakte een ingredient kaal aan en loopt nu ook door
  `create_ingredient`; die kent daarvoor `is_organic` en `gewicht_per_stuk_g`. Bij Korenschoof
  waren er zo tien ingredienten ontstaan zonder categorie, allergenen of voeding, waaronder een
  "Pindakaas" en een "Ei" zonder allergeen.
  Let op het verschil tussen de twee lookups: de duplicaat-poort in `sourcing/views_review.py`
  kijkt naar alle namen, actief en gearchiveerd, want de unique-constraint `(tenant, name)` telt
  gearchiveerde records mee en `archive_ingredient` hernoemt niet. Zonder die tak zou een
  gearchiveerde naamgenoot stil aan de pakbonregel gekoppeld worden, met `is_organic` en
  `gewicht_per_stuk_g` in de prullenbak. De service weigert datzelfde geval fail-closed en de view
  vertaalt dat naar een 400. De melding stuurt bewust naar "kies een andere naam": een gearchiveerd
  ingredient is niet te herstellen en niet te hernoemen (`ingredient_update_api` filtert op
  `is_active`), dus herstellen zou naar een knop wijzen die niet bestaat.
- **De fix werkt alleen vooruit.** Ingredienten die eerder kaal via de pakbon zijn ontstaan, worden
  door niets gerepareerd: `fill_nutrition` vult alleen voeding, geen allergenen en geen categorie,
  en een bestaand ingredient wordt nooit overschreven. Die records blijven handwerk in de
  kennisbank, waar ze in de "aandacht"-telling staan zodra ze in een recept gebruikt worden.
- **De tabel wordt per 100 g deeg berekend, niet per 100 g gebakken product.**
  `calc/integrations.py::_compute_nutrition` deelt door `total_dough_weight`. Bij een tenant met
  bakverlies boven nul staat het etiket daardoor ongeveer dat percentage te laag; bij bakverlies
  nul klopt het exact. Los spoor, want het raakt de rekenkern en niet deze feature.

## Wat je hier niet moet doen

- **Niet** migratie `0021_populate_nutrition_seed` aanpassen. Dat is een bevroren kopie van de
  tabel; uitbreiding hoort in `nutrition_data.py`.
- **Niet** fuzzy matching toevoegen aan `suggest_nutrition_for_name`. Alleen een expliciete alias
  of de vaste uitgangen-regel.
- **Niet** de `is_complete`-check uit `_build_nutrition` halen om "toch iets te tonen". Een te lage
  tabel is een verkeerd etiket.
- **Niet** deels gevulde ingredienten laten vullen door `fill_nutrition`. Alleen als alle 7 velden
  leeg zijn; wat de bakker zelf invulde wint.
