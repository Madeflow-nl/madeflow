# Google Reviews op de webshop-homepage

## Wat het doet

Op de homepage van de webshop staan de recensies die klanten op Google achterlieten,
met de gemiddelde score en het totale aantal. De bakker vult in de backoffice onder
Instellingen > Bedrijf haar Google Place ID in, meer is er niet te bedienen. De
nieuwste recensie staat vooraan; alleen 4 en 5 sterren worden getoond, hoogstens vijf.

## Waarom het bestaat

Een nieuwe klant die twijfelt tussen twee bakkers kijkt naar wat anderen zeggen.
Die recensies staan al op Google, dus vragen we ze daar op in plaats van de bakker
te laten overtypen. Blijft de lijst hangen op een jaar oude tekst, dan werkt het
averechts: het lijkt of er niets meer gebeurt.

## Waar de code leeft

- `core/services/google_reviews.py` → ophalen bij de Places API en cachen.
  `fetch_google_reviews()` (losse recensies), `get_review_summary()` (score, aantal
  en recensies samen, dit is wat de homepage gebruikt), `reviews_cache_key()` /
  `summary_cache_key()` / `clear_review_caches()` (de cache-sleutels en het legen).
- `shop/services/homepage_service.py` → `get_google_reviews_for_display()` filtert
  op 4 sterren en hoger, kapt af op vijf en maakt sterren, initialen en ingekorte
  tekst voor het template. `build_shop_home_context()` hangt het aan de homepage.
- `core/views_settings_bedrijf.py` → `BedrijfSettingsView.handle_post()` bewaart het
  Place ID en leegt daarna de caches van het oude én het nieuwe ID.
- `core/forms.py` → `BedrijfForm`, veld `google_place_id`.
- `branding/services/brandkit.py` → los hiervan: `GOOGLE_WRITE_REVIEW_URL` bouwt uit
  hetzelfde Place ID de "schrijf een review"-link voor de QR-bedankpagina.
- Settings-sleutel: `GOOGLE_PLACES_API_KEY` (`bakery_backoffice/settings/base.py`).

De koppeling is eenrichting en leesbaar zonder OAuth: één API-sleutel voor het
platform, geen tenant-koppeling. Niet te verwarren met de Google Business Profile
sync (`docs/features/google-business-profile-sync.md`), die juist vanuit MadeFlow
naar Google schrijft en wel per tenant gekoppeld wordt.

## Sortering

Standaard vraagt MadeFlow Google om de nieuwste recensies (`reviews_sort=newest`): dan staat
een verse recensie vooraan. Bij veel zaken zijn de nieuwste echter alleen sterren, zonder
tekst. Een weergave zonder datum mag daarom `sortering="most_relevant"` meegeven aan
`get_review_summary()` / `get_google_reviews_for_display()`: Google's eigen keuze, vaker met
tekst maar ook ouder. Alleen het websiteontwerp Atelier doet dat
(`shop/services/atelier.py::atelier_recensies`). Een onbekende waarde wordt `newest`.

## Cache

Google wordt niet bij elke paginaweergave bevraagd. Een geslaagde ophaal blijft
`CACHE_TIMEOUT` (6 uur) staan, een foutantwoord `ERROR_CACHE_TIMEOUT` (5 minuten).
Dat verschil is er met opzet: een hik bij Google mag niet een halve dag als "geen
recensies" blijven hangen.

Onder Instellingen > Bedrijf staat bij de Google-koppeling een knop **Recensies
verversen**. Die leegt de cache, zodat de eerstvolgende paginaweergave weer bij
Google langsgaat. Zonder die knop staat een nieuwe recensie tot zes uur vast, en
dat is precies het moment waarop een bakker hem wil laten zien.

Elke sortering heeft een eigen samenvattingssleutel; de sleutel van `newest` is ongewijzigd en
**Recensies verversen** leegt ze allemaal. De sleutel draagt zowel het tenant-id als het place_id, zodat twee tenants met
hetzelfde Place ID elkaars cache niet lezen. Wijzigt de bakker haar Place ID, dan
leegt de settings-view beide sleutels en is de eerstvolgende weergave weer vers.

## Hoe je het test

```
python manage.py test core.tests_services_google_reviews core.test_google_place shop.tests_services_reviews_volgorde
```

- `test_clear_leegt_beide_caches_van_die_tenant` - legen raakt reviews én samenvatting.
- `test_clear_laat_andere_tenant_met_zelfde_place_id_staan` - tenant-isolatie van de cache.
- `test_clear_dwingt_een_verse_ophaal_af` - na legen gaat de volgende aanroep echt naar Google.
- `test_verversen_leegt_beide_caches` - de knop doet wat hij belooft.
- `test_verversen_laat_een_andere_bakkerij_met_rust` - de cache van een andere
  tenant met hetzelfde Place ID blijft staan.
- `test_change_google_place_id_leegt_de_echte_review_caches` - door de echte cache heen,
  niet met een mock (zie de valkuil hieronder).
- `test_nieuwste_review_blijft_vooraan` - de volgorde van Google blijft staan.
- `test_fetch_bewaart_een_foutstatus_kort` - een foutantwoord krijgt de korte timeout.

## Wat je hier niet moet doen

- **Niet** een cache-sleutel ter plekke samenstellen. Gebruik `reviews_cache_key()`,
  `summary_cache_key()` en `clear_review_caches()`. Toen het tenant-id aan de
  schrijfkant werd toegevoegd (`76d3e9c26`) bleef de leeg-kant een sleutel zonder
  tenant-deel typen; het legen deed daardoor niets en recensies stonden vast tot de
  timeout. De test die dit moest dekken controleerde een gemockte `cache` op precies
  die verkeerde sleutel en was groen. Test de cache dus door de echte cache heen.
- **Niet** de volgorde van de recensies veranderen. Google levert ze op
  `reviews_sort=newest`, dus nieuwste eerst; hier stond een `random.shuffle` die dat
  weggooide. Wil je variatie op de homepage, los dat in het template op, niet door de
  volgorde te schudden die de bakker juist wil zien.
- **Niet** de filter op 4 sterren en hoger verwarren met een bug. Die is bewust: de
  eigen homepage is geen klachtenpagina. Gevolg is wel dat een nieuwe recensie van
  3 sterren of lager nooit verschijnt, ook niet als het de allernieuwste is.
- Let op: het endpoint is de Places API (Legacy). Google zet die uit voor nieuwe
  klanten en raadt migratie naar de nieuwe Places API aan. Zolang wij één
  platformsleutel gebruiken werkt het, maar bij uitbreiding naar meer tenants is dit
  het eerste wat je moet nakijken. `reviews_sort` bestaat alleen op de legacy-versie.
