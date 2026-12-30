# Wrapper-extra als baker's-percentage van de basisdeeg-bloem (live)

**Status**: gebouwd op `feature-import-basisdeeg-variant` (engine + import + GATE + ontkoppel,
C1-C6); nog niet gemerged/gedeployd. Plan `docs/plans/PLAN_WRAPPER_EXTRA_PERCENTAGE.md`, commitplan
`docs/commitplan/wrapper_extra_percentage/`.
**Aanleiding**: gevonden tijdens het bouwen van [recept-import-basisdeeg-variant](recept-import-basisdeeg-variant.md)
(spoor 2). Een extra (soaker) op een basisdeeg-wrapper schaalde niet mee met het aantal/grootte.

## Probleem

Een variant-recept is een wrapper: een basisdeeg-koppeling (`role=basisdeeg`) naar een bestaand deeg
plus een of meer extra's (bv. Pain Germe = Liberte-deeg + een Soaker). In het oude model werd zo'n
extra opgeslagen als een **vast aantal grammen** en kreeg het basisdeeg het **rest-gewicht**
(`percentage=None`). Twee gevolgen, allebei fout voor de bakker:

1. **De extra schaalt niet mee.** De engine geeft een gram-component zonder schaalfactor zijn rauwe
   `amount_grams` terug (`recipes/services/calc/engine.py:244-247`), en de rest-gewicht-modus zet die
   schaalfactor op `None` (`engine.py:78-95`, `_calc_gram_basisdeeg`). Bak je 5 broden, dan blijft de
   soaker op zijn vaste gram-getal hangen terwijl het basisdeeg alle schaling opslokt. Bewezen: qty
   1/2/5 -> soaker blijft 90 g (zou 90/180/450 moeten zijn). `target = quantity × piece_weight ×
   loss_factor` (`engine.py:42`) schaalt wel, maar de vaste extra volgt niet.
2. **Niet ontkoppelbaar.** Een rest-gewicht-basisdeeg is niet schoon terug te zetten naar een plat
   recept (de "vul de rest"-eigenschap zit op de basisdeeg-rol; een platte rij kent die niet). Dit was
   tripwire T2 in het ouderplan.

## Het model

Een soaker (of elke extra) is in de bakkerij **altijd een percentage van de bloem in het
hoofdrecept**. Een bloemloze laag (soaker) normaliseert intern op zijn eigen totaal (=100) en is dan
x% van de hoofdbloem - de match-laag rekent die verhouding al uit (`structure_match.py`, `_ratios`:
"Een bloemloze laag (soaker) normaliseert tegen zijn totaal"; lagen relatief aan de eigen bloem=100).

De wrapper heeft geen eigen bloem; die zit in het gelinkte basisdeeg. De engine **leent die bloem als
gedeelde basis** `F`:

- Het basisdeeg draagt zijn **live** gewicht-per-**hoofddeeg-bloem** bij (`_basisdeeg_ratio` =
  totaalgewicht / de top-level eigen bloem van het basisdeeg, NIET de totale tree-bloem - zo blijft de
  extra stabiel als een sub-recept/grandchild later anders gemodelleerd wordt).
- Elke extra is een percentage van diezelfde hoofddeeg-bloem `F`.
- `target = F × (basisdeeg-ratio + Σ extra-% + eigen-%)/100`. Los `F` op, en alles volgt en schaalt
  mee met `target`. Wiskundig een lineaire vergelijking met één oplossing.

Bewezen met een wegwerp-prototype (`/tmp/proto_soaker_pct.py`): qty 1 -> totaal 900 / soaker 91,47;
qty 2 -> 1800 / 182,95 (=2x); qty 5 -> 4500 / 457,37 (=5x). Lineair en reconcilieert.

## Waarom live, niet bevroren

Je zou de basisdeeg-ratio ook als een vast getal kunnen opslaan (strategie A). Dat schaalt ook, maar
de ratio **bevriest**: wijzig je later het bron-recept (bv. Liberte's hydratatie), dan klopt de
gewichtsverhouding van de variant niet meer. Daarom berekent de engine het gewicht-per-bloem van het
basisdeeg **live** (strategie B): de variant volgt het bron-recept volledig, geen verborgen drift.
Echt single-source (de engine is leidend; zie de calc-architectuur en
`docs/plans/PLAN_RECEPT_CALC_NESTING.md`).

## De invariant

**Eén canonieke wrapper-vorm; import en handmatige wizard produceren dezelfde data.** Een variant =
een `RecipeComposition(role=basisdeeg)` (engine rekent zijn gewicht live) + de extra's als
**percentage** van de basisdeeg-bloem. Beide invoerpaden landen op die vorm:

- **Import** (`recipes/services/recipe_import/confirm.py` + `basisdeeg_takeover.py`): de extra wordt
  als percentage geemitteerd (uit de structure_match-ratio), niet meer als `amount_grams`.
- **Wizard** (`static/js/sheets/common/io.js`, `buildComponentForCard:145-160`): een extra naast een
  basisdeeg wordt consistent als percentage geemitteerd.

Bewaakt door de reconciliatie-GATE (`recipes/tests/test_recipe_import_basisdeeg_reconcile.py`):
wrapper-vorm == inlined vorm op grammen, kostprijs en massabalans, **plus** dat de extra meeschaalt
(qty 1/2/5). De bestaande invariant-tests (`test_basisdeeg_service.py` wrapper==ontkoppeld;
`test_calc_nested_regression.py` made==consumed) blijven de ondergrens.

## "Niet"-gotchas

- **Engine = single source.** De doorrekening verandert op één plek (`_calc_node`); lezers (kostprijs,
  massabalans, declaraties, family_grouping) volgen vanzelf. Lezer-code niet aanraken.
- **Calc-hot-path.** De wijziging zit in de meest-gebruikte calc-functie. Gewone recepten (eigen bloem,
  geen basisdeeg) en pure-wrappers (geen extra) moeten exact hetzelfde blijven rekenen - brede
  regressie-gate vóór merge (tripwire T3).
- **Geen migratie.** Geen modelveld; `RecipeComposition.percentage` bestaat. De basisdeeg-koppeling
  slaat niets bevroren op (engine rekent live); alleen extra's gaan van grammen naar percentage.
- **Anti-dubbeltel blijft.** Een gedeeld voordeeg dat al in het basisdeeg zit, telt één keer (het wordt
  bij import gedropt, niet als eigen link gehouden).
- **Ontkoppelen werkt nu (T2 opgelost).** `ontkoppel_basisdeeg` materialiseert een rest-gewicht-basisdeeg
  (`percentage is None`) als eigen rijen, net als bij 100% - de variant is reversibel zonder dat de
  getallen veranderen (round-trip-test, qty 1+5). Spoor-2 (editor-knop) kan de service veilig aanroepen.
- **Bekende beperking.** Een extra in **vaste grammen** op een wrapper schaalt niet mee: de import
  (pct-only) en de wizard (gram-modus) vallen daar terug op grammen. De pct-route is schaal-correct en
  de natuurlijke bakkers-manier. Gelogd in de vault
  (`wrapper-extra-pct-only-import-valt-terug-op-vaste-grammen`).
