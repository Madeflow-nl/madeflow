# Kassa: tafel opslaan (parked sale)

## Opgegaan in de zaal (v4, september 2026)

Deze feature is vervangen. De knop "Tafel opslaan" bestaat nog, maar zet het
mandje sinds v4 op een **echte tafel** in de zaal in plaats van op een los kladje;
het losse kladje en de top-tab "Tafels" zijn uit de UI gehaald. Waarom: een tafel
is geen mandje dat je parkeert, maar een eigen ding dat je opent en bewerkt. Zie
`docs/features/kassa-tafelplan.md`.

Het `HeldCart`-model, de service, de vier endpoints en de nachtelijke opruiming
blijven nog een release staan, maar **er is geen enkele UI meer die ze aanroept**:
`grep -rn "held-cart" templates/ static/js/kassa/` geeft nul treffers. Ze staan er
alleen nog om een terugweg te hebben als v4 tegenvalt; opruimen is een apart
vault-item. Alles hieronder is de geschiedenis van het kladje tot die
opruim-commit.

---

> Status: gebouwd (Blok A + B van `docs/plans/PLAN_KASSA_TAFEL_OPSLAAN.md`,
> COMMIT_1 t/m COMMIT_11). Lokaal op branch `feature-tafel-opslaan`; nog niet
> gepusht/gedeployed (zie "Open" onderaan).

## Wat en waarom

De kassamedewerker kan het huidige mandje opslaan onder een vrij label (bijv.
"Tafel 3"), het later op elke kassa terugladen om er producten op te blijven
aanslaan, en afrekenen via de bestaande betaalflow. Doel: een klant die nog niet
afrekent (zit aan tafel, komt zo terug) blokkeert de kassa niet.

Visueel anker: `docs/mockups/kassa_tafel_opslaan_2026-06-18.html` (5 states) +
`docs/mockups/kassa_mandjeregel_varianten_2026-06-18.html` (mandje-regel Variant A).

## Los kladje, geen order

Een opgeslagen tafel is een **los kladje** (`HeldCart`), server-gedeeld zodat het
op elke kassa terugkomt. Het is bewust **geen `Order`** en levert **geen omzet**
tot het wordt afgerekend (fail-closed, schone boekhouding). Afrekenen loopt via de
bestaande `checkout_counter_sale()`; pas dan ontstaat een order met omzet.

## Resume-semantiek v1 (delete-on-resume) + tafel-lifecycle

Een tafel aantikken = de regels terug in het lokale mandje **en het server-kladje
direct verwijderen** (onder een rij-lock, `select_for_update`). Het actieve apparaat
"neemt" de tafel over, zodat twee kassa's niet hetzelfde kladje dubbel grijpen.
Nooit-hervatte kladjes worden door de einde-dag-opruiming verwijderd.

Lifecycle (na UX-polish):
- **Opslaan** maakt het mandje daarna **leeg** (scherm vrij voor de volgende klant).
- **Tafel sluiten** = de tafel **terugzetten in de lijst** met de huidige inhoud
  (re-park) + mandje leeg. Een lege tafel wordt alleen losgekoppeld. Zo is de flow
  rond: open tafel → aanpassen → sluiten (weer opgeslagen) óf afrekenen (verbruikt).
- **Afrekenen** wist de actieve-tafel-staat (kladje was al weg via delete-on-resume).
- **Terugladen op het betaald-scherm** verlaat eerst die staat (`_resetIfDone`, zelfde
  pad als een nieuw product). De auto-reset van het betaald-scherm (30 s, `newSale`)
  raakt nooit een mandje met inhoud of een actieve tafel; anders was een teruggeladen
  tafel weg terwijl het kladje al verwijderd was (incident Korenschoof 5 sep 2026). Spec:
  `tests-browser/unit/kassa-tafel-paid-reset.spec.js`.

## Scope v1

Alleen de **Verkoop**-modus. Bestelling/afhaal/bezorg-parkeren, een visueel
tafelplan, hernoemen na opslaan en live-sync tussen apparaten vallen buiten v1
(zie "Buiten scope" in het plan en de vervolg-items in de vault).

## Datamodel: rijke snapshot

`HeldCart` (`kassa/models.py`): tenant-gescoopt (`TenantQuerySet`), met `cashier`,
`label`, `lines` (JSON), `created_at`/`updated_at`/`resumed_at`. Migratie
`kassa/migrations/0006`.

`lines` bewaart de **rijke mandje-snapshot** (de frontend `orderLines`: naam,
prijs, opties, plaatje), niet de kale koop-intentie. Daardoor toont terugladen het
mandje direct zonder de productcatalogus te reconstrueren. De snapshot is
**display-only en niet de prijs-autoriteit**: afrekenen converteert via
`cartLinesPayload()` naar de checkout-vorm en **herprijst server-side**
(`create_order`), dus een prijswijziging tussen opslaan en afrekenen is veilig.

## Lagen

- **Serializer** (`kassa/serializers.py`): `SaveHeldCartSerializer` (label niet-leeg
  + `lines` = `ListField(DictField)` met XOR-validatie `productId`/`isFree`),
  `HeldCartIdSerializer` (id-buitendeur voor weggooien/terugladen). ADR-0002.
- **Service** (`kassa/services/held_cart.py`): `save_held_cart` (fail-closed: lege
  label/lines geweigerd), `list_held_carts` (tenant-scoped, niet-hervatte,
  nieuwste eerst), `discard_held_cart`, `resume_held_cart` (delete-on-resume,
  `ResumeResult`). Elke betekenisvolle actie schrijft `log_activity`
  (`tafel_opgeslagen`/`tafel_weggegooid`/`tafel_hervat`); geen AuditLog (held-cart
  is geen order-mutatie).
- **Views + urls** (`kassa/views.py`, `kassa/urls.py`): `api/held-cart/save|list|
  discard|resume/`, elk `@login_required` + `@role_required(CASHIER)` +
  `@require_http_methods`. Fout-mapping: save `ValueError` -> 400; discard/resume
  `ValueError` (onbekend/cross-tenant) -> 404.
- **Frontend** (`static/js/kassa/tafels.js` + `static/css/kassa/tafels.css`):
  mixin `kassaTafelsMixin()`, gemerged in `window.kassaVerkoop`. Opslaan-modal
  (label + Tafel 1-6 chips), "Opgeslagen tafels"-paneel (kaarten: label, aantal,
  tijd + prullenbak), actieve-tafel-banner + "Mandje van Tafel X"-kop. Safari-14-safe.

## Endpoints

| Endpoint | Methode | Doel |
|---|---|---|
| `api/held-cart/save/` | POST | mandje opslaan -> `{id, label}` |
| `api/held-cart/list/` | GET | openstaande tafels -> `{carts:[{id,label,line_count,created_at}]}` (geen euro-totaal: intentie zonder prijs-autoriteit; bedrag verschijnt na terugladen) |
| `api/held-cart/discard/` | POST | tafel weggooien -> `{ok}` |
| `api/held-cart/resume/` | POST | tafel terughalen -> `{lines, label}` + verwijdert het kladje |

## Opruimen einde dag

`kassa/management/commands/opschonen_held_carts.py` verwijdert per (niet-demo)
tenant de kladjes met `created_at` van vóór vandaag (`--dry-run`-optie). Crontab-
regel in `scripts/crontab` (04:00). **De host-crontab op de server activeren is een
aparte (rode) deploy-stap.**

## Kruislinks kassa <-> backoffice

Het kassa-profiel (`kassa/templates/kassa/profiel.html`) heeft een "Naar de
backoffice"-link; de backoffice-sidebar (`templates/base.html`) een "Kassa"-link.
Beide openen in een nieuw tabblad (`target=_blank`) en gebruiken de host-helpers
`tenant.get_backoffice_url()` / `tenant.get_kassa_url()` (`core/models/tenant.py`).

## Viewport-fit (los, COMMIT_2B + polish)

De **Verkoop**-modus is op tablet+ viewport-locked (`@media (min-width:769px)` +
marker `.k-pos-fit` op de Verkoop-root): past in `100dvh`, alleen het productraster
scrollt intern, mandje + Afrekenen altijd in beeld. De **Bestelling**-modus deelt
`.k-verkoop` maar is form-zwaar (klant/levering/tijdslot/notities + picker) en is
daarom juist een **scrollend paneel** (`section[data-panel="bestelling"]
{overflow-y:auto}`) — niet viewport-locked. Telefoon houdt overal normale
paginascroll + vaste onderbalk.

## Nieuwe order vanuit Orders

De Orders-balk (Afhalen/Geschiedenis) heeft een "+ Nieuwe bestelling"-knop die naar
de Kassa-tab in de bestelling-modus springt. Verkoop- en Bestelling-modus houden
elk hun eigen mandje (bestaand kassa-gedrag); dit is de bewuste entry naar een
nieuwe order i.p.v. cart-overdracht tussen de modi.

## UI-redesign (na iPad-tests)

Na de bouw is de kassa-UI in een paar rondes aangescherpt op echt iPad-gebruik
(anker: `docs/mockups/kassa_verkoop_compact_2026-06-19.html` +
`docs/mockups/kassa_orders_modals_2026-06-19.html`):

- **Compact mandje**: groot totaal + kleine subtotaal/btw op één rij (`.k-totaal`),
  "Tafel opslaan" en "Mandje legen" naast elkaar (`.k-cart-acties`).
- **Tafels in de topbar**: segment `[Kassa | Orders | Tafels]`; "Tafels" opent de
  opgeslagen-tafels-lijst (event `kassa:tafels-open`).
- **Actieve tafel in de Mandje-kop**: de aparte volle-breedte "Tafel X"-banner is
  vervangen door de tafelnaam in de Mandje-kop + een "Tafel sluiten"-knop en een
  accent-rand om het mandje (geen layout-verschuiving meer).
- **Picker-kop uitgelijnd**: de Verkoop-picker is één witte kaart met een kop-rij
  ("Assortiment" links, zoek + categorie-chevron rechts) op dezelfde hoogte als de
  Mandje-kop ernaast. Gescoopt op `.k-pos-fit` (alleen Verkoop).
- **Orders-tab breed**: kaarten en balk op `max-width: 1024px`; de balk heeft rechts
  een inklapbare zoekknop + "Nieuwe bestelling", met de Afhalen/Geschiedenis-
  schakelaar links.
- **Grote gecentreerde modals** (`.k-modal`-schil): klik op een afhaal-order opent
  een grote detail-modal (alle info + actie-keuze) i.p.v. een inline-uitklap;
  "Artikelen toevoegen" gebruikt dezelfde modal-schil. `.k-modal-*` zijn aparte
  classes (niet `.k-retour-*`, dat blijft de bottom-sheet voor geschiedenis-retour).

## Open (rode stappen, de productowner)

Push, deploy-test, feature-server-E2E, **host-crontab activeren**, iPad-live-check
(host-gerouteerd, niet lokaal te renderen), feature->main, prod.
