# Tijdsblokken voor afhaal: invul-UX

De instellingen-tab "Tijdsblokken voor afhaal" waarmee een bakker per locatie de
afhaal-tijdsblokken inricht. Deze feature tilt de invul-UX van functioneel naar
uitmuntend zonder het datamodel te wijzigen: alle bestaande modellen (`Tenant`,
`PickupLocation`, `PickupSlot`) en services blijven staan, we bouwen erbovenop.

## Wat

Zeven verbeteringen, gefaseerd over COMMIT_1 t/m COMMIT_7:

1. **Auto-opslaan toggles** (COMMIT_1): de hoofd-toggle (tenant) en de per-locatie
   toggle slaan zichzelf op zodra je ze omzet, zonder losse opslaan-knop. Een kort
   "Opgeslagen"-vinkje bevestigt. Het capaciteit-getal houdt wel zijn eigen knop
   (je typt het, dus een knop is daar logisch).
2. **Genereer-service** (COMMIT_2): blokken berekenen uit de openingstijden.
3. **Genereer-UI** (COMMIT_3): knop per locatie + bloklengte-keuze.
4. **Neem over van [dag]** (COMMIT_4): blokken van de ene dag naar de andere kopieren.
5. **Effectieve capaciteit + waarschuwingen** (COMMIT_5): altijd de werkende waarde
   tonen (geerfd of afwijkend), plus waarschuwen bij config-gaten.
6. **Klant-preview** (COMMIT_6): de bestaande bezettings-tabel herframen zodat de
   bakker ziet wat de klant straks kiest.
7. **Een-klik startpunt** (COMMIT_7): bij eerste keer aanzetten meteen een volle week.

## Waarom

Drie pijnpunten weg (dubbel-voelende opslaan-knop, elk blok handmatig intypen, geen
kopieer/overname) plus drie "10-makers": live klant-preview, config-gap
waarschuwingen, en een een-klik startpunt. Doel: een bakker die de feature voor het
eerst aanzet heeft binnen een klik een kloppende week, ziet wat de klant kiest, en
wordt gewaarschuwd zodra een dag stil leeg blijft.

## Waar de code leeft (per laag)

- **View**: `core/views_settings_tijdsblokken.py` (`TijdsblokkenSettingsView`).
  Geregistreerd in `core/views_settings.py` `TAB_REGISTRY`. Alleen HTTP: form binden,
  service of `update_fields` aanroepen, redirect. POST routeert op een `action`-token.
- **Forms**: `core/forms_tijdsblokken.py`. Alle user-input loopt via een Form
  (geen `request.POST.get()` voor user-data). `action` is dispatch-routing, geen data.
- **Services**: `orders/services/slot_admin.py` (blok-CRUD, vanaf COMMIT_2 ook
  genereren/overnemen), `slot_occupancy.py` (bezetting), `slot_capacity.py`
  (effectieve capaciteit). Services zijn het fail-closed vangnet (ADR-0002 R2).
- **Template**: `templates/settings/_tab_tijdsblokken.html`.
- **CSS**: `static/css/backoffice/settings.css` (o.a. `.saved-hint`, `.occ-cell`).

## Auto-opslaan detail (COMMIT_1)

- De hoofd-toggle en de locatie-toggle zitten elk in een eigen mini-form met een eigen
  `action`-token (`save_tenant_toggle`, `toggle_location`) en geen opslaan-knop.
- JS hangt een `change`-listener op de toggle-checkbox die `form.requestSubmit()`
  aanroept. Backoffice draait in een beheerde omgeving met JS gegarandeerd, dus geen
  fallback-knop (die zou de "voelt dubbel"-fix juist ondermijnen). Zonder JS verstuurt
  de toggle niet en blijft de data consistent (geen halve opslag).
- Het schuifje-veld is in de form niet verplicht, het capaciteit-veld wel. Bij het
  opslaan van alleen de toggle injecteert de server zelf de huidige capaciteit in de
  form-data zodat de validatie slaagt, en persisteert daarna alleen `time_slots_enabled`
  via `update_fields`. Zo wist een toggle-opslag het capaciteit-veld niet, en omgekeerd.
- Het "Opgeslagen"-vinkje is gekoppeld aan de redirect via een eenmalige sessie-flag
  (`tijdsblokken_saved`), niet aan de toggle-staat. De flag wordt in `get_tab_context`
  gepopt en doorgegeven als `saved_marker`, zodat het vinkje na een page-load niet
  opnieuw verschijnt.
- De scroll-positie blijft behouden over de redirect via het bestaande
  `sessionStorage`-scrollherstel (het submit-event vuurt ook bij `requestSubmit()`).

## Genereer-service detail (COMMIT_2)

In `orders/services/slot_admin.py`, naast de bestaande blok-CRUD:

- `slots_for_window(open_from, open_until, block_minutes) -> list[tuple[time, time]]`:
  pure rekenkern zonder DB. Verdeelt `[from, until)` in blokken van `block_minutes`
  (30/60/90) en neemt een laatste, mogelijk korter, restblok mee. Valideert de
  bloklengte fail-closed (`ValidationError`).
- `generate_slots_for_day(tenant, location, weekday, block_minutes, *, overwrite=False)`:
  leest `location.opening_schedule[str(weekday)]`. Gesloten of leeg = lege lijst (dag
  ongemoeid). Met `overwrite` worden de bestaande blokken van die (locatie, weekdag)
  eerst verwijderd; zonder `overwrite` is een dag die al blokken heeft een no-op (geen
  stille dubbele blokken). Gegenereerde blokken erven de capaciteit (`capacity_override=None`).
- `generate_slots_for_week(tenant, location, block_minutes, *, overwrite=False)`: loopt
  weekdag 1-7 in één `transaction.atomic`, slaat via `bulk_create` op. Gesloten dagen
  worden overgeslagen, dus handmatige blokken op gesloten dagen blijven staan.

Tests: `orders/tests_slot_admin.py` (`SlotsForWindowTests` puur, `GenerateSlotsServiceTests`
+ `CopySlotsServiceTests` persist). De UI (knop per locatie + bloklengte-keuze) volgt in COMMIT_3.

## Read-side: effectieve capaciteit + waarschuwingen (COMMIT_5)

Twee puur-tonende features op data die `get_tab_context` al laadt (geen extra query):

- **Effectieve capaciteit altijd zichtbaar.** Elk blok wordt in `get_tab_context`
  verrijkt met `effective_capacity` (via `get_effective_capacity` uit
  `orders/services/slot_capacity.py`, cascade slot -> locatie -> tenant) en
  `is_capacity_override`. De chip toont de werkende waarde ("cap. 5") met een
  `title`/styling-onderscheid tussen "geërfd van standaard" en "afwijkend". Het
  locatie-capaciteitveld toont eronder de effectieve waarde + herkomst.
- **Config-gap waarschuwingen.** `orders/services/slot_warnings.py`
  `config_warnings(location, opening_schedule, slots)` is een pure functie die de
  al-geladen slots meekrijgt en informatieve hints teruggeeft: "open op [dag] maar
  nog geen blokken" en "blok valt buiten de openingstijden". Ze worden in `.form-hint`
  -stijl getoond ("Let op: ..."), zijn nooit blokkerend en houden geen actie tegen
  (fail-closed geldt voor data-integriteit, niet voor deze UX-nudges).

Tests: `orders/tests_slot_warnings.py` (`ConfigWarningsTests`, pure functie) + `ReadSideContextTests`
in `core/tests_settings_tijdsblokken.py` (context-verrijking).

## Compacte layout (order-detail-stijl)

De per-dag-sectie is een compacte chip-layout in de vormtaal van de order-detailpagina,
niet de oude muur van invoervelden. Alles is gescoped onder `.tijdsblokken-settings`
(`static/css/backoffice/settings.css`) zodat de andere settings-tabs hun eigen
card-header/-title houden. Accent-tinten via `color-mix(... var(--color-accent) ...)`
zodat ze de tenant-huisstijl volgen.

- Elke dag is één rij (`.day-row`): dagnaam + openingstijden in een vaste linkerkolom,
  de blokken als chips (`.slot-chip`) rechts. Gesloten dagen tonen grijs met "Gesloten".
- De genereer-knop + bloklengte zitten in een getinte balk (`.slots-toolbar`).
- **Klik-om-te-bewerken**: een blok-chip is een delete-form (× verwijdert) met een
  klikbaar label; klikken wisselt naar een inline edit-form (`update_slot`). "+ blok"
  wisselt naar een leeg `create_slot`-form. De JS (onderaan de template) togglet alleen
  zichtbaarheid tussen de display-chip en het bijbehorende form; de server-acties en
  veldnamen blijven identiek aan COMMIT_1-4.
- "Neem over van" is een dropdown-menu waarin elke dag een submit-knop is
  (`name=source_weekday`) binnen één `copy_day`-form (service `copy_slots_from_day`,
  form `CopyDayForm`; view-tests `CopyDayFormTests`/`CopyDayViewTests`).

## Hoe testen

- `python manage.py test core.tests_settings_tijdsblokken orders.tests_slot_warnings --keepdb -v0`
- Vanaf COMMIT_2 ook `orders.tests_slot_admin` voor de genereer/overname-services.

## Niet doen

- Geen datamodel-wijziging, geen migratie.
- Geen periode-override voor losse datums (kerst): apart gelogd in de MadeFlow Tracker,
  buiten scope van dit plan.
- Geen automatische per-blok capaciteit-tapering (rush-hour): apart idee, niet nu.
</content>
</invoke>
