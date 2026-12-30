# ADR-0026: Een website leest alleen de stekkerdoos; een ontwerp is een map

- **Status**: Geaccepteerd
- **Datum**: 2026-11-29
- **Context**: Plan `docs/plans/PLAN_WEBSITE_STEKKERDOOS.md`, gebouwd en gemerged op `feature` (merges `720df59c4`, `dcc932292`, `852d214ba`). Achteraf vastgelegd: het besluit stond alleen in het plan en in `docs/features/website-stekkerdoos.md`.

## Context

Het Atelier-ontwerp haalde zijn gegevens uit losse services (`shop/services/atelier.py`) en uit `build_shop_home_context`, dat modelobjecten en QuerySets teruggeeft en taalgevoelig is. Elk nieuw ontwerp of maatwerk voor één klant betekende dus Python erbij, en de homepage-view groeide mee.

MadeFlow wil meer ontwerpen (Atelier, later Gelato en Winkel), maatwerk per klant (eerste klant: De Zaaikamer) en andere makers dan bakkerijen (ijssalon, webshop). Daarnaast moet dezelfde informatie vindbaar zijn voor AI (`/llms.txt`), en wil de eigenaar later eventueel een losse voorkant of app kunnen aansluiten zonder de bron te verbouwen.

Zonder één vaste bron komen dezelfde vragen per ontwerp terug: welke prijs is publiek, welke tekst mag op een gecachte pagina en hoe blijft bakkerij A uit de cache van bakkerij B.

## Beslissing

### Regel 1: één bron, request-vrij en plat

`site_gegevens(tenant, taal)` in `shop/services/site.py` is de enige bron voor wat een website over een maker toont. Ze geeft frozen dataclasses met alleen platte waarden (tekst, getallen, datums, tuples), nooit modelobjecten of QuerySets, en `naar_dict()` geeft dezelfde gegevens JSON-klaar. Daardoor kan dezelfde functie later zonder verbouwing achter een read-only endpoint.

`assortiment(tenant, taal)` is een tweede ingang voor het hele assortiment (`/llms.txt`). Die zit bewust niet in `SiteGegevens`, zodat de homepage niet het hele assortiment opbouwt.

### Regel 2: het contract groeit alleen

`CONTRACT_VERSIE = 1`. Binnen versie 1 komen velden er alleen bij; weghalen of de betekenis veranderen is versie 2. `ContractTest` in `shop/tests_services_site.py` bewaakt dat. De namen zijn algemeen (`maker`, `aanbod`, `volgend_moment`), zodat elke maker dezelfde stekkerdoos gebruikt.

### Regel 3: een ontwerp is een map en leest alleen `site`

Een ontwerp of maatwerk is sjabloon, CSS en JS, zonder Python. `kies_sjabloon` (`shop/services/ontwerpen.py`) kiest de eerste die bestaat: `maatwerk/<slug>/`, dan `webshop/ontwerpen/<ontwerp>/`, dan `webshop/thema/`. Alles behalve het gewone thema krijgt `site` in de context en leest niets anders. Een slug of ontwerp met andere tekens dan `a-z0-9-` doet niet mee.

### Regel 4: maatwerk staat nooit in deze code

Maatwerk komt uit de privé-repo `madeflow-maatwerk` (`maatwerk/` naast de code of `MADEFLOW_MAATWERK_DIR`). Zonder die map werkt alles. In de bestelmodule mag maatwerk alleen een stylesheet, een kopband en een voet leveren. Een fout in een blok valt terug op de gewone weergave (`maatwerk_blok`). `check_maatwerk` kijkt elke klantmap na.

### Regel 5: alleen wat al publiek is

De stekkerdoos bevat alleen de consumentenprijs, nooit een persoonlijke prijs. Recensies krijgen alleen gemiddelde en aantal sterren, niet de feedbacktekst uit de reviewmail. Voorraad per dag blijft in de bestelmodule. De cachesleutel bevat tenant, taal, ontwerp, generatie en contractversie. Een wijziging verhoogt de generatieteller per tenant (`shop/receivers.py`).

## Alternatieven overwogen

1. **Per ontwerp een eigen view of context-functie** (zoals `atelier_context`). Afgewezen omdat elk nieuw ontwerp en elk maatwerk dan Python kost en de vragen over prijs, privacy en cache per ontwerp opnieuw beantwoord moeten worden.
2. **Nu al een losse voorkant met een publieke site-API.** Niet gekozen omdat er geen afnemer is: dat kost een tweede deploy en een sleutelbeheer zonder gebruiker. De platte, versioneerde bron houdt die weg open (Regel 1).
3. **Modelobjecten doorgeven aan het sjabloon**, zoals `build_shop_home_context`. Afgewezen omdat een sjabloon dan elke relatie kan aflopen (verborgen queries, lekken van velden) en de uitvoer niet te serialiseren of te cachen is.
4. **Maatwerk als map in deze repo.** Afgewezen omdat huisstijl, teksten en beelden van klanten niet in openbare code horen.

## Gevolgen

**Positief**
- Een nieuw ontwerp of maatwerk is een map; de homepage-view wordt korter in plaats van langer.
- Prijs-, privacy- en tenantregels staan op één plek en zijn één keer getest.
- `/llms.txt`, JSON-LD en ontwerpen lezen dezelfde gegevens.

**Negatief / risico**
- Een ontwerp dat iets nodig heeft wat niet in het contract staat, moet wachten tot het veld erbij komt.
- Een queryset-`update()` stuurt geen signaal; zo'n wijziging is pas na hooguit 60 seconden zichtbaar.

**Mitigaties**
- Velden toevoegen mag binnen v1 en is goedkoop; de contracttest vangt weghalen.
- De cachetijd is 60 seconden, zodat ook een gemiste generatie snel bijtrekt.

**Open**
- Nog niet echt request-vrij: `kaartregels` (via `_aanbod`) roept `reverse("shop-products")` aan, en dat werkt alleen met de winkel-urlconf van een verzoek. Buiten een verzoek (shell, taak, later een API) geeft het `NoReverseMatch` (open punt in het plan, 27 nov 2026).
- Gelato en Winkel als tweede en derde ontwerp; Korenschoof blijft voorlopig op Klassiek.

## Bronnen

- `docs/plans/PLAN_WEBSITE_STEKKERDOOS.md` - plan, keuzes en open punt request-vrij
- `docs/features/website-stekkerdoos.md` - contract v1, ontwerpen, maatwerk, cache
- `shop/services/site.py` - `site_gegevens`, `assortiment`, `als_tekst`, `CONTRACT_VERSIE`
- `shop/services/ontwerpen.py` - `kies_sjabloon`
- `shop/tests_services_site.py` - `ContractTest`, tenant- en cachetests
- `docs/reference/STEKKERDOZEN.md` - het stekkerdoos-patroon naast pin, boekhouding en kassa-apparatuur
- Zelfde patroon: ADR-0020 (pinterminal), ADR-0022 (boekhoudpakket), ADR-0024 (kassa-apparatuur)
