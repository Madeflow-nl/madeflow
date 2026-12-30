# Feature: kassa-mandje-persistentie (overleeft refresh/swipe)

Het kassa-mandje is client-side Alpine-state. Zonder persistentie wist een refresh, een per-ongeluk-swipe of een verdwaalde tab-sluit het hele mandje. Deze feature bewaart het mandje in `localStorage` (zoals de webshop-cart), herstelt het bij page-load en wist het bij een afgeronde verkoop/bestelling. Plus een expliciete "Mandje legen"-knop zodat een vorig mandje niet tussen klanten blijft plakken.

## Wat

- Het mandje (`orderLines`) wordt na elke mutatie (toevoegen / qty +/- / verwijderen) naar `localStorage` geschreven en bij page-load teruggelezen.
- **Aparte sleutel per modus**: `kassa_verkoop_cart` (Verkoop) en `kassa_bestelling_cart` (Nieuwe bestelling), zodat de twee mandjes elkaar niet overschrijven.
- Het mandje wordt gewist (state + storage) bij een **afgeronde verkoop** (`checkoutStep = 'paid'`, contant/pin én QR) resp. een **geplaatste bestelling** (`placed`), en bij de reset-knoppen `newSale()` / `newOrder()`.
- Een **"Mandje legen"**-knop (footer, alleen zichtbaar bij gevuld mandje) wist mandje + storage handmatig.
- **Fail-safe**: corrupte JSON of geen `localStorage` (private mode / quota) → lege mand of in-memory doorwerken, nooit een crash.

## Waarom

Tracker/recon #6 (kassa-verbeteringen): aan een drukke balie is een per-ongeluk-refresh of swipe die het halve mandje wist een echte ergernis en foutbron. De webshop-cart deed dit al via `localStorage`; de kassa trok hierin gelijk.

## Waar de code leeft

- `static/js/kassa/cart.js` (`window.kassaCartMixin`): de helpers `loadCart()` / `saveCart()` / `clearCart()` + `cartStorageKey`. `saveCart()` wordt aangeroepen aan het eind van `addToCart` / `incQty` / `decQty` / `removeOrderLine`. Safari-14-stijl (`var`, try/catch, geen moderne API's).
- `static/js/kassa/verkoop.js`: zet `cartStorageKey = 'kassa_verkoop_cart'`, roept `loadCart()` in `init()`, en `clearCart()` bij `'paid'` (beide paden) + in `newSale()`.
- `static/js/kassa/bestelling.js`: zet `cartStorageKey = 'kassa_bestelling_cart'`, roept `loadCart()` in de bestaande `init()`, en `clearCart()` bij `placed`-success + in `newOrder()`.
- `templates/kassa/verkoop.html` + `templates/kassa/bestelling.html`: de "Mandje legen"-knop (`.pos-btn-secondary`, `x-show` op gevuld mandje).

De kassa-JS is **niet** esbuild-gebundeld (directe `<script>`-includes in `kassa/templates/kassa/shell.html`), dus er is geen bundle om te herbouwen.

## Hoe testen

- JS-unit: `tests-browser/unit/kassa-cart.spec.js` (`npm run test:browser:unit`) — save→load herstelt, corrupte JSON → lege mand, `clearCart` leegt state + storage, save zonder key = no-op. Vereist `node_modules` (niet in sub-worktrees; draait in CI / main-worktree).
- Handmatig: kassa Verkoop → product toevoegen → refresh → mandje blijft; afrekenen → mandje leeg; "Mandje legen" werkt; idem Nieuwe bestelling met de eigen sleutel.

## Wat NIET doen

- Niet eeuwig laten plakken: altijd wissen bij checkout-/bestel-success én via de knop.
- Geen gedeelde sleutel tussen Verkoop en Nieuwe bestelling (kruisbesmetting).
- Geen backend/endpoint: het mandje blijft client-side; de autoritatieve order-berekening doet `create_order` server-side.
