# Vraagvoorspeller (forecasting)

## Wat

De vraagvoorspeller voorspelt per toekomstige bak-dag de te verwachten vraag (aantal stuks) per tenant, zodat de bakker ovens/batches plant en grondstoffen op de echte vraag inkoopt. Fase 1 levert een transparante baseline-engine (geen ML-infra) plus een read-only API, gevalideerd op Korenschoof.

Plan en fasering: `docs/plans/PLAN_VRAAGVOORSPELLER.md` (13 commits, specs in `docs/commitplan/PLAN_VRAAGVOORSPELLER/`).

## Kernprincipes

- **Afhaaldatum-ankering.** De voorspelling ankert op de echte bak-/afhaaldag, niet op de bestel-/plaatsingsdatum. Op de plaatsingsdatum piekt de weekdagvorm fout (druk di/wo/do = wanneer besteld); op de afhaaldatum is het echte patroon zaterdag-piek. Historische bronnen: de oude WooCommerce-shop (meta `pickup_date`, eenmalige CSV-seed, feb 2025 t/m apr 2026) plus MadeFlow-orders op `production_date` (vanaf apr 2026), samen ~17 maanden aaneengesloten bak-dag-historie. De bronnen overlappen niet (elke order zit in één systeem): vraag per dag wordt opgeteld.
- **Segment-aanpak.** B2B en particulier hebben een ander ritme (B2B = stabiele weekbestellingen; particulier = weer-/vakantie-/seizoensgevoelig). Alleen MadeFlow classificeert B2B betrouwbaar (`Customer.is_business`); het WooCommerce-bedrijfsnaamveld onderschat B2B en wordt niet gebruikt voor de split. Modelaanpak: B2B voorspellen uit MadeFlow-only en extrapoleren, totaal uit de volle historie, particulier = totaal - B2B.
- **Empirische multipliers, geen aangenomen richting.** Regio-schoolvakanties (Noord/Midden/Zuid apart) en weer krijgen multipliers die per tenant uit de eigen historie geleerd worden. Voor Korenschoof (regio Noord): eigen-regio-vakantie = rustiger, Zuid-vakantie = drukker; voor een bakker in Zuid kan dat omgekeerd liggen. Bij te dunne historie: multiplier neutraal (1) + lage confidence.
- **Dichte dagen tellen niet mee** en krijgen voorspelling 0 (hergebruik van `PickupLocation.open_days` + `blocked_dates_for`, geen eigen open/dicht-model).

## Feature-flag (fail-closed)

De hele feature staat achter `Tenant.forecasting_enabled` (`core/models/tenant.py`, `BooleanField(default=False)`), zichtbaar in de Django-admin bij de andere MadeFlow feature gates (fieldset "Vraagvoorspeller", `core/admin.py`). Zelfde patroon als `accounting_enabled` en `voorraad_actief`: aanzetten via de admin bij afname. Fail-closed: geen flag = geen forecasts (de nightly recompute en het API-endpoint checken de flag; tenants zonder flag krijgen nooit forecast-data).

## Waar de code leeft

- `forecasting/` - de app (Fase 1: skelet; modellen en services volgen per commit).
- `forecasting/services/` - providers (locatie, kalender, weer, open/dicht) en de baseline-/backtest-services.
- `core/models/tenant.py` - `forecasting_enabled` feature gate.

## De baseline-engine (`forecasting/services/baseline.py`)

De baseline is bewust transparant (geen ML) en scheidt **vorm** van **niveau**:

- **Seizoensindex** per serie: het gemiddelde per (weekdag × maand) gedeeld door het totaalgemiddelde. Schaalvrij, dus oudere, lagere-volume-historie levert nog steeds het juiste *relatieve* weekpatroon. Te weinig samples in een cel valt terug op een weekdag-only-index, dan op 1.0.
- **Actueel niveau** (de expliciete groei-term): het gemiddelde over de laatste 8 weken beschikbare historie, zodat de voorspelling meegroeit met het volume in plaats van omlaag getrokken te worden door oude data.
- **Voorspelling** = niveau × seizoensindex. Dichte dagen (`openday.is_open`, COMMIT_7) krijgen 0 en tellen niet mee in de gemiddeldes.
- **Drie series**: `totaal` (alle sources/segmenten), `b2b` (alleen MadeFlow + zakelijk, want alleen MadeFlow classificeert betrouwbaar) en `particulier = totaal − b2b`. `b2b` en `particulier` worden apart voorspeld; het dagtotaal is hun som. De uitvoer landt in `DailyForecast` (`forecasting_dailyforecast`), per (dag, segment), met `predicted_low`/`predicted_high` (nu gelijk aan `predicted_qty`; de echte band komt in COMMIT_10).
- **Confidence** (0..1) uit celdekking + historie-lengte; B2B krijgt een extra discount wegens de korte MadeFlow-historie. Fail-safe: geen historie geeft een 0-voorspelling met confidence 0, nooit een crash of deling door nul.

## Quantiel-motor baseline-v2 (`forecasting/services/quantile_baseline.py`)

Waar v1 het **gemiddelde** per weekdag voorspelt, leert v2 de **hele verdeling** per weekdag uit de open-dagen-historie en geeft een quantiel `q` terug (recency-gewogen: exponentiële halfwaardetijd ~8 weken, zodat recente weken zwaarder wegen). Zo kun je op een **service-level** bakken (bijv. P80: genoeg op 8 van de 10 dagen) i.p.v. het gemiddelde, wat de kern is van de derving-vs-nee-verkopen-afweging. Fail-safe: een weekdag met minder dan 3 waarnemingen valt terug op alle open dagen samen; leeg geeft 0. De motor levert alleen de kern-quantiel; de multipliers, nowcast-floor, band en open/dicht-0 blijven de gedeelde laag.

v2 draait als **aparte `model_version="baseline-v2"` naast v1** (`build_baseline(..., model_version="baseline-v2", quantile=...)`): beide sets forecasts staan samen in `DailyForecast` (uniek per `tenant, date, segment, model_version`), zodat de backtest ze eerlijk vergelijkt vóór er ooit omgeschakeld wordt. De **model-logica van v1 blijft ongemoeid** (v2 vervangt 'm niet, v1-rijen worden niet overschreven) en v1 is dus nog steeds de fallback; wél profiteert v1 van dezelfde invoer-correcties als v2 (uitschieter-exclusie A5, censored-reconstructie B5) - dat zijn data-kwaliteit-verbeteringen op de gedeelde demand-invoer, geen model-wijziging, zodat de A/B puur het model isoleert.

## Newsvendor-output (`forecasting/services/newsvendor.py`)

Welk quantiel je bakt bepaalt de **newsvendor**-afweging: het optimale bak-aantal is het quantiel op de kritieke fractie `CF = marge / (marge + dervingskosten)` (restwaarde 0). Onder-bakken kost de gemiste marge, over-bakken kost de kostprijs van het weggegooide. Voor typische bakkerij-marges (71-90%) valt CF rond 0,8, dus **v2 bakt standaard op P80** (`SERVICE_LEVEL_DEFAULT`). De `bake_quantile()`-override-haak is aanwezig maar nog leeg: per-product-CF uit de eigen marge komt zodra de kostprijs per product in het systeem staat (die is er nu niet), tot dan tenant-breed P80. De v2-band is quantiel-gebaseerd: `predicted_low`/`predicted_high` = P50/P90 uit de motor, met dezelfde multiplier geschaald als het bak-punt, en omvat altijd het punt + de geboekte ondergrens. De pinball-backtest (B1) meet v2 op dezelfde bak-fractie.

## Vraag-reconstructie uit de kassa (`forecasting/services/demand_reconstruct.py`)

De verkoop is niet de vraag: op een dag dat je uitverkocht was, stonden er klanten die niets konden kopen, dus de echte vraag lag hoger dan wat je verkocht (**censored demand**). De kassa vangt dat als nee-verkopen (`kassa.LostSale`, A1). De reconstructie (B5) tilt de dag-vraag met die nee-verkopen op vóór de fit; de ophoging landt in het particulier-segment (walk-in retail; B2B bestelt vooruit). Een over-dag (`kassa.Leftover`, A2) zonder nee-verkopen was niet uitverkocht en blijft dus exact (geen ophoging). Forecasting leest de kassa-modellen alleen (schone afhankelijkheidsrichting). **Fail-safe / no-op zonder data**: zolang er nog geen `LostSale`-rijen zijn, is de correctie leeg en verandert de demand niet, dus B5 activeert vanzelf zodra de kassa-data begint te stromen.

## Backtest (`forecasting/services/backtest.py`)

Een walk-forward backtest meet de skill op de totale dagvraag: per testdag wordt het model gefit op uitsluitend de historie ervóór en de voorspelling vergeleken met de werkelijkheid. Naast de baseline draait een **naïeve referentie** (gemiddelde van dezelfde weekdag in de laatste 4 weken). De uitslag (`BacktestResult`) rapporteert per kant zowel **MAE/MAPE** (puntfout) als **pinball/quantile-loss** op de bak-fractie (`pinball_tau`, default 0,8), met `beats_naive` en `beats_naive_pinball`. De acceptatielat per tenant beslist de productowner met de echte Korenschoof-cijfers (menselijke toets boven groene test); de backtest levert alleen de meetlat.

Waarom pinball naast MAE (B1): voor spiky/lage-volume versvraag is MAE/MAPE de verkeerde lat. De echte afweging is derving vs nee-verkopen (newsvendor): je wilt een service-level-quantiel, geen gemiddelde. Pinball-loss straft onder-voorspellen (misgelopen verkoop) op tau=0,8 vier keer zwaarder dan over-voorspellen (derving), precies de asymmetrie waarop de bakker plant. De quantiel-motor die hierop stuurt komt in B2.

## Multipliers (`forecasting/services/multipliers.py`)

Op de kern-voorspelling komen empirische multipliers, elk uit de eigen historie geleerd als `gemiddelde vraag op dagen met conditie X / totaalgemiddelde` (richting niet aangenomen), per-signaal geclampt en neutraal bij te weinig data: de **feestdag-golf**, per-regio-schoolvakantie (noord/midden/zuid apart, zodat het tekengevoelige effect klopt) en een weer-multiplier. Ze worden per serie gefit en multiplicatief toegepast met een totaal-clamp als vangnet tegen stapeling.

De **feestdag-golf** (B4) behandelt een feestdag als opbouw → piek → dal i.p.v. één platte multiplier, in vier posities met aflopende prioriteit (een dag valt in één positie): vroege aanloop (2-3 dagen ervoor, `aanloop_feestdag`), dag-ervoor (`dag_voor_feestdag`), de piek zelf (feestdag×weekend of ×weekdag) en de naklap/dal (1-2 dagen erna, `na_feestdag`). Voor Korenschoof leert dat empirisch de aanloop hoog (mensen slaan in vóór Kerst/Pasen) en de dagen erna laag (iedereen heeft al). Vensters: aanloop 3 dagen, naklap 2. Per-product-heterogeen is Fase C.

## Nowcast-blend (`forecasting/services/nowcast.py`)

Voor nabije datums wordt de voorspelling scherper gemaakt met de reeds-binnengekomen voorbestellingen (open orders met toekomstige `production_date`, nooit `completed`): een **ondergrens** (de voorspelling zakt nooit onder wat al geboekt is) plus een **lead-time-signaal** dat het reeds-geboekte vergelijkt met de historische booking-pace (hoeveel is er N dagen vooraf normaal al geboekt) en de baseline additief bijstelt. Geen/te dunne historie degradeert naar alleen de ondergrens.

## Bandbreedte (`forecasting/services/band.py`)

`predicted_low`/`predicted_high` komen uit de historische spreiding per weekdag (percentiel-ratio's t.o.v. de mediaan), verbreed bij lage confidence of dunne historie. De band omvat altijd de puntschatting én de reeds-geboekte ondergrens.

De volledige flow per segment: **kern-baseline → multipliers → nowcast → band**; het dagtotaal is de som van de segmenten.

## Nightly recompute (`forecasting/management/commands/`)

`recompute_forecasts` draait nachtelijk (crontab 02:00) voor elke tenant met `forecasting_enabled=True` (fail-closed), per-tenant `try/except` zodat één kapotte tenant de rest niet meesleept. Per tenant: demand verversen uit de laatste completed orders (`build_madeflow_demand`), de komende 14 dagen herberekenen (`build_baseline`), en `actual_qty` terugvullen op gepasseerde forecast-rijen (voorspeld-vs-werkelijk vanaf dag 1). De `build_baseline`-delete is tot de horizon-datums ingeperkt, zodat die predicted-vs-actual-trail bewaard blijft. `check_schoolvakantie_data` (crontab jaarlijks 1 mei) waarschuwt zodra het aankomende schooljaar in de statische JSON ontbreekt. De weer-multiplier staat in de nightly bewust neutraal (`weer_fn=None`): live weer-fitting zou honderden losse Open-Meteo-calls per tenant per nacht doen; efficiente gebatchte activering is een follow-up.

## Read-only API (`forecasting/views.py`)

`GET /api/forecasting/forecasts/` levert de forecast-rijen (date, segment, predicted_qty/low/high, confidence, model_version) van de host-tenant. Bakker-interne planningsdata, dus `permission_classes = [IsAuthenticated, RolePermission, ForecastingEnabledPermission]` met `required_role = ROLE_BAKER`: de ingelogde user moet actieve `TenantStaff` van de host-tenant zijn én de feature-flag moet aan staan (flag uit = 403). De queryset is altijd `DailyForecast.objects.for_tenant(request.tenant)`; de optionele `date_from`/`date_to`-filter loopt via `ForecastQueryForm` (geen raw `request.GET`). Read-only; er zijn geen schrijf-endpoints.

## Gefaseerde aanpak

- **Fase 1 (dit plan)**: datalagen (locatie, kalender, weer, vraaghistorie op (dag, segment, product)-granulariteit, gebeurtenissen), transparante baseline (weekdag x maand + groei-term + multipliers + nowcast-blend met bandbreedte), backtest tegen een naïeve referentie, nightly recompute met voorspeld-vs-werkelijk, read-only DRF-endpoint. Geen UI.
- **Fase 2 (later)**: lerend model (volledige weer-interacties), per-product-voorspelling voor grondstof-inkoop (de opslag is er al op voorbereid), invoer-UI's voor sluitingen en gebeurtenissen, visuele weergave in de planning, derving-feedback.
