# Vrije verkoop / los bedrag

> Status: het **datamodel + service + read-side** (COMMIT_0..11, plan
> `docs/plans/PLAN_VRIJE_VERKOOP_LOS_BEDRAG.md`) ging mee in de v2.38.0-batch naar
> `feature`/`main` (lokaal, nog niet gedeployed). De **UI is daarna herzien** naar één
> gedeelde "Diversen"-tegel + modal (plan `docs/plans/PLAN_VRIJE_VERKOOP_DIVERSEN_TILE.md`,
> COMMIT_1..7 op `feature-vrije-verkoop`) — zie "UI: gedeelde Diversen-tegel + modal"
> hieronder. Mergen/deployen blijft de rode grens van de productowner.

## Wat
De bakker kan zowel in de kassa (touchscreen-POS) als in de backoffice een **los bedrag**
afrekenen dat geen product uit de catalogus is: een bedrag intikken, een BTW-tarief kiezen,
optioneel een omschrijving meegeven (statiegeld, een los broodje, een bestelling-op-maat).
Het bedrag stroomt met het juiste BTW-tarief mee in de dagomzet en de boekhouding (Moneybird)
en verschijnt netjes op bon, pakbon en factuur.

## Waarom
Niet alles wat over de toonbank gaat staat in de catalogus. Vóór deze feature kon een
orderregel niet zonder product bestaan (`OrderLine.product` was een verplichte FK), dus een
los bedrag was alleen te boeken via een schijnproduct. Dat vervuilt de catalogus en de
boekhouding. Een product-loze regel met een eigen BTW- en grootboek-snapshot lost dat op.

## Datamodel (COMMIT_1)
`OrderLine` (`orders/models/order_line.py`) ondersteunt nu een regel zónder product:

- **`product`** is nullable geworden (`null=True, blank=True`). De FK blijft
  `on_delete=PROTECT` — een product met bestaande regels blijft beschermd. Een vrije regel
  heeft simpelweg `product = NULL`.
- **`line_description`** (`CharField(max_length=200, null=True, blank=True)`) — het vrije
  label van de regel (bv. "Statiegeld" of "Diversen 9%"). Bewust apart van `custom_text`
  (dat is tekst-op-product, bv. "Gefeliciteerd Sarah").
- **`ledger_category`** (`CharField(max_length=50, null=True, blank=True)`) — grootboek-code
  als **snapshot** op de regel. Voor een vrije regel bepaalt dit op welke grootboekrekening de
  omzet boekt; de snapshot overleeft het wijzigen/verwijderen van de bronpreset (zelfde
  filosofie als `tax_rate`). `max_length=50` matcht de bron `Category.ledger_category` zodat
  de snapshot verliesvrij is. Leeg/NULL = de bestaande default-fallback ("0000").

`__str__` is None-veilig: zonder product valt het label terug op `line_description`, en
anders op `"vrij bedrag"`, zodat admin/logging niet crashen zodra er één vrije regel bestaat.

De BTW-velden die een vrije regel nodig heeft bestonden al en zijn al nullable:
`tax_rate`, `total_tax`, `unit_price_incl` (snapshots, ADR-0006).

## Read-side (COMMIT_0 + COMMIT_2)
De lezers van `OrderLine.product` zijn None-veilig en tonen het vrije label:

- **COMMIT_0** (`be5c479d`) maakte alle `line.product.<x>`-lezers None-veilig met neutrale
  fallbacks (voorwaarde om het veld nullable te maken onder de whole-repo mypy-gate). Product-
  aggregaties (capaciteits-check, klant-statement-matrix, productie-matrix, herbestellen) slaan
  een vrije regel over: die verbruikt geen product-capaciteit en is niet herbestelbaar.
- **COMMIT_2** zet het label echt aan: de display-lezers tonen `line_description` voor een
  product-loze regel — order-edit-serialisatie (`_serialize_order_line`), factuur-snapshot
  (`invoice_service._build_line_items_snapshot`), de kassa-afhaal-lijst
  (`afhaal_edit._serialize_lines`) en de orders/afhaal-lijst-API (`order_list_api`). `product_id`
  blijft `None`, `is_shipping` blijft `False`, een ontbrekend product-plaatje wordt `""`.
- **Dagomzet/boekhouding**: `daily_revenue._get_ledger_category()` honoreert de
  `ledger_category`-snapshot van de regel, zodat vrije omzet op de juiste grootboek boekt i.p.v.
  de default "0000". De category-naam in de dagomzet-breakdown blijft voorlopig bewust "Overig"
  (de preset-naam komt in COMMIT_5).
- **COMMIT_3** maakt de render-paden af: de templates `confirmation.html` (webshop-bon),
  `quickview.html` en `_scripts_block.html` (order-detail; daar voorkomt het ook een kapotte
  `productId`-JSON), én de Python-builders die COMMIT_2 miste — de bevestigings-/herinneringsmail
  (`notifications.context._helpers`), de kassa-receipt (`orders.services.receipt`) en de pakbon-PDF
  (`packing_slip_reportlab` + `_v2`) — tonen nu allemaal `line_description` voor een vrije regel.
  De factuur-PDF was al goed (leest de `_build_line_items_snapshot` van COMMIT_2).
- **Open beslissing**: de klant-statement-matrix en de productie-matrix zijn per-product opgebouwd
  en slaan een vrije regel over (COMMIT_0); of/hoe die getoond moet worden is nog niet besloten.

## Schrijf-kant (COMMIT_5)
De gedeelde service `orders/services/free_line.py` maakt een vrije regel aan:

- **Het tarief komt ALTIJD server-side** — uit een tenant-eigen `FreeLinePreset` óf een tenant-eigen
  `VatCategory` ("Overig"). Nooit een client-tarief. Het **bedrag** is wél client-supplied (de bewuste
  doorbraak): ondergrens > 0, optioneel plafond (kassa), en een `log_activity`-audit op elke vrije
  verkoop. Fail-closed bij een onbekende/inactieve preset, een VatCategory van een andere tenant,
  een bedrag ≤ 0, of een bedrag boven het plafond.
- `resolve_free_line()` (geen DB-schrijf) berekent prijs/BTW via hetzelfde `_calculate_line_prices`-
  pad als producten (incl-invoer eerst naar excl via `incl_to_excl`), zodat **order-totaal ==
  factuurtotaal**. `create_free_line()` maakt de `OrderLine(product=None, …)` + de audit.
- `OrderLineInput` draagt nu een XOR: een regel is **OF** een product (`product_id`) **OF** een vrij
  bedrag (`free_amount` + `preset_id`/`vat_category_id`). `create_order` krijgt een `actor` voor de audit.
- De grootboek-snapshot komt uit de preset; bij "Overig" blijft hij leeg → de read-side-default "0000".
  De "bestaat in de tenant-ledger-mapping"-check zit NIET hier maar blijft fail-closed op het
  Moneybird-boekmoment (`accounting_sync`) — anders zou een vrije verkoop blokkeren vóór accounting-setup.

> Eén service, twee buitendeuren: de kassa-serializer (COMMIT_6) en de backoffice-form (COMMIT_8)
> voeden hem.

## Kassa-buitendeur (COMMIT_6)
De DRF-kassa-API accepteert nu een vrije regel:

- `_CheckoutLineSerializer` (`kassa/serializers.py`) draagt naast `product_id` ook `free_amount`,
  `preset_id`, `vat_category_id` en `description`, met een XOR-`validate()` (product ⊕ vrij) + de eis
  dat een vrije regel een `preset_id` óf `vat_category_id` heeft (nette 400). De zware fail-closed zit
  al in de service (twee lagen, ADR-0002).
- `checkout_counter_sale` mapt een vrije-regel-dict naar `OrderLineInput(... incl_vat=True ...)` (de
  kassa tikt het INCL-bedrag) met `amount_cap=DEFAULT_KASSA_FREE_AMOUNT_CAP` (module-default € 250,
  vervangen door een per-tenant kassa-instelling in COMMIT_10). De kassamedewerker (`request.user`)
  gaat als `actor` mee zodat de `log_activity`-audit wéét wie de vrije verkoop deed.
- Een service-`ValueError` (onbekende preset / vreemde-tenant VatCategory / bedrag ≤ 0 / > plafond)
  wordt door de `checkout`-view al naar een 400 vertaald. Idempotentie (dubbelklik) blijft werken.

## Alle betaalwegen delen één regel-mapper (hotfix 25 juli 2026)
Een vrije regel moet door **elk** toonbank-kanaal kunnen, niet alleen door contant en pin.
Dat was niet zo, en dat brak op 25 juli 2026 de QR-betaling in productie:

- **Storing**: stond er een los bedrag in het mandje, dan gaf `POST /api/qr/start/` een 502
  ("netwerkfout" op het kassascherm). `start_counter_qr_payment` greep rechtstreeks naar
  `line["product_id"]`, dat een vrije regel niet heeft, en gooide een `KeyError`. Geen enkele
  QR-betaling met een los bedrag was mogelijk. Er ging geen geld verkeerd: de fout viel vóór het
  aanmaken van de Mollie-betaling, dus er ontstond geen order en geen half-afgemaakte betaling.
- **Oorzaak**: de buitendeur (`_CheckoutLineSerializer`) liet een vrije regel toe, maar alleen het
  contant- en pin-pad hadden de bijbehorende omzetting. Het QR-pad en `place_order_for_later`
  ("Nieuwe bestelling") hielden hun eigen inline product-mapping. De vrije-regel-feature
  (`8e6e3d42`) raakte die twee paden nooit.
- **Fix**: de omzetting "payload-dict naar `OrderLineInput`" leeft nu op één plek,
  `orders/services/line_input.py::line_input_from_payload`, en alle vier de kanalen gebruiken hem:
  afrekenen, pin, QR en order-voor-later. Een nieuw kanaal erft het gedrag automatisch.
- **Plafond mee**: `start_counter_qr_payment` krijgt het kassa-plafond via `free_amount_cap` van de
  caller. QR was anders een achterdeur om `KassaSettings.max_free_amount` te omzeilen. Het
  self-service-ophaalpunt geeft geen plafond mee, want die buitendeur staat geen vrije regels toe.
- **Les**: een buitendeur die meer accepteert dan de laag erachter aankan is geen 400 maar een 502.
  Verbreedt een feature de toegestane regel-vorm, dan moet elk pad dat die vorm kan ontvangen mee.

## UI: gedeelde "Diversen"-tegel + modal (PLAN_VRIJE_VERKOOP_DIVERSEN_TILE)

> De per-scherm-panelen uit COMMIT_7/9 hieronder zijn **vervangen** door één gedeelde
> ingang. `static/js/kassa/free_amount.js` en `static/css/backoffice/order_create_free.css`
> zijn **verwijderd**.

De vrije-verkoop-ingang is nu een vaste **"Diversen"-tegel** in de gedeelde product-picker
(`templates/orders/_product_picker.html` + `static/js/product-picker.js`), die op **alle vijf
de staff-picker-schermen** meekomt: kassa Verkoop, kassa Bestelling, kassa Afhaal-upsell,
backoffice order-aanmaak en order-detail ("+ Product toevoegen"-modal).

- **Tegel**: een wit "Losse verkoop"-vak (zelfde frame als de producttegels, géén accent-rand —
  die betekent "in mandje"), in "Alles" + een synthetische "Diversen"-tab; bij >20 producten een
  nette lijst-rij. Klik opent de modal.
- **Modal** (`pos-free-*`-classes in `static/css/components/_picker_diversen.css`, geladen door de
  picker-include zodat het overal meekomt; volledig **zelf-stylend** want `bo-btn`/`form-input`
  laden niet op de kassa):
  - **Bedrag**: op de kassa (touch) een decimaal-numpad; op de backoffice een bedrag-veld.
    Aantal-stepper (bedrag-per-stuk × aantal).
  - **BTW**: drie vaste vierkante knoppen **Hoog / Laag / Geen** (uit de tenant-BTW-tarieven, hoog
    eerst). Achter de knop: standaard de omzet-rekening, **tenzij** er voor dat tarief een
    `FreeLinePreset` met eigen grootboek is ingesteld — dan pakt `selectFreeBtw` die preset
    ("standaard, tenzij ingesteld"). Vervangt de oude preset-namen + "Overig"-keuze.
  - **Incl/excl-btw-hint** onder het bedrag, reactief op de prijscategorie van de order (B2C incl,
    B2B excl; via de `inclVatFn`-picker-optie). Kassa = altijd incl.
  - Optionele **omschrijving** (bewust niet verplicht); zonder getypte tekst valt de regel-
    omschrijving terug op de preset-naam (bv. "Diversen 9%").
  - Plafond (kassa, anti-vingerfout): de picker leest `data-free-amount-cap` van de body
    (backoffice heeft die niet → geen client-plafond). De server blijft de gate.
- **Bedrading**: de modal dispatcht één `product-picker:add`-event met een `isFree`-payload; elke
  consumer herkent die zelf — de kassa-mandje-kern (`cart.js` `_addFreeToCart`, voor
  Verkoop/Bestelling/Afhaal-upsell), order-aanmaak (`order-create.js`) en order-detail
  (`order-detail.js` `_doAddLine` → de gedeelde `AddOrderLineSerializer`-buitendeur). Geen
  modal-logica in de consumers.
- **Config-feed**: `GET /orders/api/free-line-config/` (CASHIER-gate) levert de presets +
  BTW-categorieën aan de modal — vervangt de oude `json_script`-feed.
- De vrije regel komt in het mandje met een **accent-rand** (`pos-order-line--free`, nu in de
  gedeelde modal-CSS). Elke commit doorliep render-check (Playwright, kassa 360px + backoffice
  desktop) + smaak-akkoord.

### Tegels Code en Korting (PLAN_KASSA_ACTIECODES)

Naast de Diversen-tegel komen op de kassa twee tegels in hetzelfde witte frame: **Code** (blad
met één tekstveld) en **Korting** (modal in de Diversen-stijl: vierkante keuzeknoppen € / %,
snelknoppen 5/10/15/25% bij procent, hetzelfde numpad). Alleen via een kassa-optie van de picker,
niet in de backoffice. Staat er een korting op de verkoop, dan zijn beide tegels grijs. Zie
`docs/features/actiecodes.md`, sectie "Kassa".

### Order-detail: het oorspronkelijke gat
Een **bestaande order** bewerken kon vóór dit plan geen vrije regel toevoegen (de "+ Product
toevoegen"-modal kende alleen producten). Nu herkent `order-detail.js addLine` de `isFree`-payload
en POST't 'm naar dezelfde `/lines/add/`-endpoint; de backend (`AddOrderLineSerializer` +
`OrderEditService.add_free_order_line`) bestond al. Dat dicht het gat dat de hele tile-herziening
startte.

## Backoffice-buitendeur (COMMIT_8)
De backoffice order-aanmaak (`orders/views/order_create.py`) accepteert nu óók een vrije regel —
dezelfde gedeelde service, een andere binding (ADR-0002: één service, twee buitendeuren):

- `_parse_lines` krijgt een free-branch + helper `_free_line_input`: een regel met `free_amount`
  (+ `preset_id`/`vat_category_id` + `description`) wordt een `OrderLineInput` zonder product.
- **Bedrag volgt de order**: `incl_vat = customer.price_category.display_incl_vat` (B2C incl,
  B2B excl). **Geen plafond** — de bakker achter het bureau wordt vertrouwd (anders dan de kassa).
- **Geen extra branch in `_handle_post`** (die zat op de radon-baseline-pin 22): een regel die
  per ongeluk én een product én een vrij bedrag draagt, geeft `product_id` mee zodat de
  service-XOR (`_validate_lines`) hem fail-closed weigert via de bestaande `except ValueError`.
  Onleesbaar bedrag → 0 → service weigert; onbekende preset → service weigert. Alles via het
  al-bestaande vangnet, nette `messages.error`.

## Backoffice-UI (COMMIT_9 — VERVANGEN)
> Het oude "+ Vrije regel"-uitklappaneel in de order-aanmaak is vervangen door de gedeelde
> **Diversen-tegel + modal** (zie "UI" hierboven). `static/css/backoffice/order_create_free.css`
> is verwijderd; `.pos-order-line--free` verhuisde naar de gedeelde modal-CSS. `order-create.js`
> herkent nu de `isFree`-payload en `updateOrderLinesJson` stuurt het aantal mee; de incl/excl-
> label-logica leeft nu als de `inclVatFn`-hint ín de modal.

## Kassa-plafond als instelling (COMMIT_10)
Het anti-vingerfout-plafond is per tenant instelbaar geworden (i.p.v. de hardcoded € 250):

- `KassaSettings.max_free_amount` (`DecimalField(null=True)`, migratie 0004). **NULL = de
  € 250-default** — de kassa is nooit ongelimiteerd; de instelling kan het plafond verhogen óf
  verlagen. Veld in `KassaSettingsForm` + de Kassa-instellingen-tab (input via Form, nette 400 op
  negatief/0). `log_activity` dekt de wijziging.
- `effective_free_amount_cap(settings)` is de single source (checkout én de client-feed): NULL →
  default. `checkout_counter_sale` leest de instelling en geeft 'm als `amount_cap` door;
  `kassa_landing` voedt de client-cap via dezelfde helper.
- Valkuil (vastgelegd): een opgeslagen waarde renderen in een `type=number`-veld eist een
  **punt-decimaal**; Django's locale-rendering maakt er "150,00" van → het veld toont dan leeg.
  Daarom formatteerde de view de waarde als `str(Decimal)`. Sinds NL-14c (dec 2026) is het veld op
  de instellingen-tab een tekstveld met `BedragField`: het toont "150,00" en neemt punt en komma
  aan (zie `docs/features/kassatelling.md`, "Meldgrens en reden").

## Preset-beheer (COMMIT_11)
De bakker beheert zijn Diversen-knoppen als kaart in de **Kassa-instellingen-tab**:

- CRUD via `FreeLinePresetForm` (ModelForm) + `FreeLinePresetActionForm` (id-buitendeur) en
  create/update/delete-handlers in `KassaSettingsView` (named submit-buttons; `log_activity` op
  elke actie; tenant-isolatie via `for_tenant`). De `vat_category`-keuzelijst is tenant-gescoped
  (fail-closed buitendeur) bovenop het model-`clean()`.
- **Grootboek = keuzelijst uit de boekhoudkoppeling**: de distinct `ProductCategory.ledger_category`-
  codes die de tenant al gebruikt (`_ledger_choices`), zodat een knop op een **al gemapte** grootboek
  boekt — de dagomzet/Moneybird-push faalt anders dicht op een ongemapte code. Geen koppeling/mapping
  → tekstveld-terugval. Reden: de "standaard regels" staan al in de koppeling; niet opnieuw verzinnen.
- UI hergebruikt het instellingen-kaartpatroon (`.card`/`.location-card`/`.location-view`/`.bo-btn`),
  geen nieuwe CSS. Render-check + smaak-akkoord.

## Rechten
Elke kassamedewerker mag een vrij bedrag aanslaan — **geen rol-grendel** (bewuste keuze). De
`log_activity`-audit op elke vrije verkoop (`free_line_sold`) is de controle op misbruik; daarom is
die dekking niet optioneel. Het **preset-beheer** (de knoppen instellen) zit achter de
eigenaar-gate van de instellingen-router (`min_role_level 40`), net als de andere Kassa-instellingen.

## Open / vervolg
- **Retour van een vrije regel** (kassa-retour) — bewust buiten scope.
- **Standaard omzet-grootboek per BTW-tarief** bij Boekhouding, zodat een nieuwe Diversen-knop het
  juiste nummer auto-default (nu kiest de bakker uit de koppeling-lijst).
- **Klant-statement-matrix & productie-matrix** slaan een vrije regel nog over (per-product
  opgebouwd) — of/hoe tonen is nog niet besloten.
- **Rol-grendel/per-tenant toggle** op vrije verkoop — mogelijke latere uitbreiding.
