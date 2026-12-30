# Kassa-data-vangst (nee-verkopen + derving)

## Wat

Twee frictieloze kassa-signalen die de vraagvoorspeller nodig heeft en die nu nergens vastliggen: **nee-verkopen** (er wilde een klant brood, maar het was op) en **derving** (wat bleef er over). Samen laten ze de **echte vraag** reconstrueren: met alleen de kassabon zie je wat je verkocht, nooit wat je had kunnen verkopen. Hoort bij `docs/plans/PLAN_VRAAGVOORSPELLER_V2.md`.

## Uitverkocht-tik (nee-verkopen) - A1

Eén tik op de "Uitverkocht"-knop in de kassa-topbar = "er stond een klant die brood wilde, maar het was op". Bewust simpel: **geen product- of aantal-vraag**, de datum is server-side vandaag. Het is een **dag-teller**: elke tik hoogt `count` van vandaag op, dus het aantal tikken is de omvang van de gemiste vraag. De knop is een **icoon-only chip** in dezelfde stijl als het cashier-poppetje (wit pilletje, goud cirkel-streep-icoon), met een teller-badge op de hoek zodra `count > 0`. Een misklik corrigeer je door **lang indrukken** (500ms, teller omlaag, nooit onder 0) - geen aparte knop, zodat de topbar rustig blijft.

Waarom dit telt voor de voorspelling: op een dag dat je uitverkocht was, is je verkoopcijfer een **ondergrens** van de echte vraag (censored demand). De tikken vertellen de voorspeller dat de vraag hoger lag dan wat je verkocht.

## Derving-vangst (over aan de toonbank) - A2

Aan het eind van de dag voert de bakker per product in hoeveel er overbleef (`Leftover`). Dit is **derving-oorzaak A** (te veel gebakken). De bestaande `production.StockCorrection` is **oorzaak B** (voorraad-correctie: gestelde stand ≠ echte stand). Beide worden als derving geboekt, maar hebben een andere oorzaak en een ander moment.

Eén **gedeeld derving-beeld**, twee bronnen: `kassa.services.derving.derving_per_product(tenant, van, tot)` telt `Leftover.aantal_over` (kassa) + de derving-correcties (`StockCorrection`, `verschil < 0`) op tot de derving per product over een periode. Zo is er geen dubbel spoor.

## Dagafsluiten-flow (invoer-UI) - A3

Een rustige eind-dag-pagina `/dagafsluiten/` (kassa-host), bereikt via een knop op de profiel-pagina (het "account-menu"). Standalone kaart in de `kpin-card`-familie, **server-rendered form zodat het ook zonder JavaScript werkt** (progressive enhancement: een +/- stepper rond een number-input). Per relevant product voer je in hoeveel er overbleef; opslaan schrijft `Leftover` (idempotent per dag, PRG met succes-strook).

**Welke producten zijn "vandaag relevant"**: de union van wat vandaag aan de winkel was, op het `production_date`-anker:
- `OrderLine` (verkocht/besteld voor vandaag, niet geannuleerd/mislukt), en
- `production.StockProduction` (los ingeplande winkelvoorraad).

De union dekt bewust ook het product dat wel gebakken maar níét verkocht is (de ergste derving, die anders nergens zichtbaar wordt). Niet de hele catalogus, alleen de relevante set (DoD: in ~30s klaar zonder gescroll).

De buitendeur is een klassieke Django-`Form` (`DagafsluitenForm`, dynamische `over_<pk>`-velden, min 0) i.p.v. een DRF-serializer, omdat dit een server-rendered pagina met geen-JS-eis is. Het wegschrijven (`save_dagafsluiten`) hergebruikt `set_leftover` (A2) per product en is fail-closed: een product-id buiten de relevante set wordt genegeerd.

### Terugblik: een vergeten dag alsnog invullen

De pagina staat standaard op vandaag, maar je kunt tot **7 dagen terug** (`DAGAFSLUIT_TERUGBLIK_DAGEN` in `kassa/forms.py`). Reden: derving wordt in de praktijk regelmatig vergeten aan het eind van een drukke dag, en zonder terugblik was dat cijfer definitief weg. Bovenin staat een datum-navigatie (pijl terug / datumveld / pijl vooruit) met een gele strook zodra je een andere dag dan vandaag invult, zodat je nooit per ongeluk in het verleden staat te tellen.

De dag komt binnen via `DagafsluitDatumForm`: leeg = vandaag, en **fail-closed** op het venster (toekomst of ouder dan 7 dagen = weigeren met een melding, niets schrijven). Bij het opslaan reist de dag mee als verborgen veld, dus de POST landt altijd op de dag die je op het scherm zag; de PRG-redirect gaat naar diezelfde dag terug. Alles achter de dag-parameter bestond al in de service-laag (`relevant_products_for_day` / `save_dagafsluiten` / `set_leftover` nemen allemaal `on_date`), inclusief de idempotentie per (dag, product): een dag opnieuw invullen overschrijft, stapelt niet. Het uitschieter-vinkje volgt de gekozen dag mee.

### Uitschieter-vinkje (dag als anomalie) - A5

Op dezelfde dagafsluit-pagina staat een vinkje **"Deze dag was een uitschieter (niet meeleren in de voorspelling)"**. Aanvinken markeert vandaag als eenmalige uitschieter (bijv. een piek door een krant/influencer) zodat de voorspeller die dag níét meeneemt in de weekdag-gemiddeldes. Het vinkje volgt de huidige stand (voorgevuld) en is idempotent: opslaan zet of verwijdert de markering.

Techniek: het `DagafsluitenForm`-veld `is_uitschieter` stuurt `forecasting.services.events.set_day_anomaly(tenant, day, is_anomalie, actor)`, dat een 1-daags `forecasting.Event` met `is_anomalie=True` (get_or_create) maakt of weghaalt (`log_activity` op beide). De baseline (`build_baseline`) telt `anomaly_dates(tenant)` bij de dichte dagen op, zodat die dagen uit de fit-gemiddeldes vallen. "Verwacht drukker" vooraf is bewust nog niet gebouwd (aparte follow-up).

Voor de voorspelling telt `Leftover` dubbel: over > 0 betekent dat je die dag níét uitverkocht was, dus de echte vraag = gebakken − over (exact; komt in B5).

## Waar de code leeft

- `kassa/models.py::LostSale` - dag-teller (tenant, date, count), uniek per (tenant, date), `TenantQuerySet`.
- `kassa/models.py::Leftover` - over per (tenant, date, product), uniek per (tenant, date, product).
- `kassa/services/leftover.py` - `set_leftover` (upsert, fail-closed op tenant + aantal) + `leftovers_for_day`.
- `kassa/services/derving.py` - `derving_per_product` (gedeeld beeld: Leftover + StockCorrection).
- `kassa/services/lost_sale.py` - `register_lost_sale` (increment) + `undo_lost_sale` (decrement, niet onder 0), `log_activity` op beide.
- `kassa/views.py` - `lost_sale_register` / `lost_sale_undo` (cashier-gated POST, geen input: dag = server-side; geen serializer nodig). URLs `api/lost-sale/` + `api/lost-sale/undo/`.
- `kassa/templates/kassa/shell.html` - de knop in de topbar (zelfstandig Alpine-component, server-authoritatief, CSRF via cookie).
- `static/css/kassa/uitverkocht.css` - eigen CSS-bestand (pos.css niet laten groeien).

## Gedrag en valkuilen

- **Server-authoritatief**: de teller volgt de server-respons (geen optimistic rollback-logica); één tik, snelle round-trip.
- **Cashier-gated + tenant-gescoopt** via host-routing, zoals de andere kassa-endpoints.
- Nog **geen forecast-integratie**: de reconstructie van de echte vraag uit dit signaal komt in een latere commit (B5).

## Tests

`kassa/tests_lost_sale.py`: service (increment/undo/per-dag), endpoints (tik hoogt op, undo verlaagt, niet-cashier 403, GET 405).

`kassa/tests_forms.py::DagafsluitDatumFormTests`: de dag-keuze (leeg = vandaag, gisteren mag, rand van het venster mag, ouder + toekomst + onzin geweigerd). `kassa/tests_dagafsluiten.py`: de terugblik end-to-end (GET toont de producten van die dag met de al ingevoerde stand, POST schrijft op die dag en markeert die dag als uitschieter, buiten het venster schrijft niets).
