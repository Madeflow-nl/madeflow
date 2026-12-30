# Allergeen-codes normalisatie

## Wat

`normalize_allergens()` in `core/allergen_service.py` mapt vrije Nederlandse/Engelse
allergeen-termen naar geldige EU-codes uit `EU_ALLERGEN_CODES`. Bijvoorbeeld
`["tarwe", "wheat", "spelt"]` -> `["gluten"]` (gemapt, gededupliceerd, gesorteerd).
Dit is de single source of truth voor de data-cleanup-command en het model-vangnet.

## Waarom

De tenant-kopie-import zette allergenen rechtstreeks via `Model.save()`. Django draait
de model-validator (`products/validators.py:validate_allergen_codes`) niet bij `save()`,
alleen bij `full_clean()`. Daardoor belandden ongeldige codes (vrije NL-termen als
"tarwe", "kaneel") in de database. Bij het later bewerken van zo'n product weigerde
de serializer de opslag met "Controleer de invoer" - de bakker kon het product niet
meer opslaan. 44 demo-producten (43 De Akkerkeuken, 1 Koekenhuis) waren zo geblokkeerd.

De fix sluit het gat met het twee-lagen-principe (CLAUDE.md): de buitendeur
(Form/Serializer) blijft ongeldige codes luid afkeuren met een 400; het save-vangnet
normaliseert als fail-closed achtervang voor elke caller die de buitendeur overslaat.

## Waar

- `core/allergen_service.py` - `normalize_allergens(codes, drop_unknown=False)`. De
  mapping is grotendeels afgeleid uit `EU_ALLERGEN_HINTS` (NL-zoektermen) plus een
  kleine expliciete extra-tabel voor termen die niet in de hints staan
  (`wheat`/`rye`/`emmertarwe` -> gluten, `soybeans` -> soy, `noten` -> nuts) en
  een tabel met legacy haakjes-subtypes uit de oude recipes-command
  (`gluten (tarwe)`, `noten (amandel)` enz. -> hun root-code).
- `core/management/commands/fix_allergen_codes.py` - de data-cleanup-command
  gebruikt deze helper voor zowel `Ingredient.allergens` (`drop_unknown=False`)
  als `Product.allergens` (`drop_unknown=True`).
- `products/models/product.py` - `Product.save()` roept bovenaan
  `normalize_allergens(self.allergens or [], drop_unknown=True)` aan als
  universeel fail-closed vangnet, zodat geen enkel schrijfpad (tenant-kopie-import,
  Django-shell, bulk, toekomstige scripts) nog ongeldige codes wegschrijft.
  De serializer/form (`validate_allergen_codes`) blijft de luide buitendeur: een
  ongeldige code via de API geeft nog steeds een 400, die wordt NIET stilletjes
  door het vangnet weggepoetst.

## drop_unknown

- `drop_unknown=True` (producten/import): onbekende termen (geen allergeen, bv.
  "kaneel", "zaden") worden gedropt, anders blijft de 400 staan bij bewerken.
- `drop_unknown=False` (default, ingredient-gedrag): onbekende termen blijven staan,
  zodat de command ze als unmapped kan loggen in plaats van stil weg te gooien.

Matching is exact en hoofdletter-gevoelig, conform de bestaande code: `"GLUTEN"`
valt niet onder een code en wordt als onbekend behandeld.

## Hoe testen

```
python manage.py test core.test_allergen_service --keepdb -v0
```

`NormalizeAllergensTest` dekt mapping, dedup, `drop_unknown` True/False, idempotentie,
gesorteerde output en de misbruikscenario's (onbekende code, lege lijst, hoofdletters).

## Niet doen

- Geen bestaande migraties aanraken (de cleanup is een command, geen data-migratie).
- Geen geldige allergenen droppen.
- Het ingredient-gedrag (`drop_unknown=False`) niet veranderen.
- Geen tweede hardcoded kopie van termen die al in `EU_ALLERGEN_HINTS` staan.
