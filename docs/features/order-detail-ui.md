# Feature: Order-detail UI (Overzicht- en Logs-tab)

## Wat
De backoffice order-detailpagina (`/orders/<id>/`): een samenhangende weergave van een bestelling met de acties op één plek en de relevante ordervelden zichtbaar. Opgebouwd uit een kop met titel + status-pill, een kop-toolbar op de tabs-rij, een statusbanner, en drie tabs (Overzicht / Communicatie / Logs).

## Waarom
De pagina miste cohesie (afwijkende kaart-koppen, wisselende border-radius, losse status-chip), de acties stonden verspreid, en veel beschikbare ordervelden werden niet getoond. Aanpak en commit-historie: `docs/plans/PLAN_ORDER_DETAIL_COHESIE.md`.

## Onderdelen (en waar ze leven)

- **Status-pill** (`detail/_page_header.html`, getinte chip in `_order_detail_cohesie.css`): de pill naast de titel krijgt een border + tint per statuskleur, expliciet in cohesie.css. Reden: de `badge--*`-regels staan in `orders-list.css`, dat alleen op de lijstpagina geladen wordt en NIET op de detailpagina (zonder de eigen chip-regels zou de pill kleurloze platte tekst zijn). De statuskleur zelf komt nog uit de `badge--*`-class via `status_badge_class`.
- **Kop-toolbar** (`detail/_toolbar.html`): alle order-acties rechts op de tabs-rij - Opslaan, + Product, Splitsen, Andere status, Annuleren, Meer-dropdown (Pakbon/Factuur/Herhalen). Eigen `recurringCreate` x-data; orderDetail-methodes via de scope-chain. Permission-gating: edit-acties op `staff_level >= 40`, Meer op `>= 20`. Status-acties verborgen voor split-parents.
- **"+ Product toevoegen"** onder de bestelregels (`detail/_order_lines.html`, `.add-line`): contextuele toevoeg-knop naast die in de toolbar, hangt aan `openProductModal()`. De modal gebruikt de gedeelde product-picker, dus is hier ook een **losse verkoop** (Diversen-tegel → modal) aan een bestaande order toe te voegen; `addLine` POST't de vrije velden naar `/lines/add/`. Zie `docs/features/vrije-verkoop.md`.
- **Bestelregel-detail** (`detail/_order_lines.html` + `detail/_scripts_block.html`): per regel custom_text, selected_options en BTW% als chips onder naam/sku. Velden zitten in de orderLines-JSON; `saveLines()` stuurt ze niet terug (snapshots, read-only).
- **Info-kaart** (`detail/_overzicht_info_card.html`): fulfilment-bewust ("Levering" + Wijze Afhalen/Bezorgen/Toonbank), juiste datum per type, bakdatum, track&trace bij bezorging, factuur-status (klant wil / aangemaakt / verstuurd / betaald), Zakelijk-sectie bij B2B (bedrijf/BTW/KvK/betaaltermijn/vervaldatum), en laatst gewijzigd.
- **Bewerk-kaart datum/locatie** (`detail/_pickup_card.html`, `staff_level >= 40`): fulfilment-bewust. Afhaal-orders: datum + locatie + (optioneel) tijdsblok, kop "Afhaalgegevens wijzigen". Bezorg-orders: alleen "Bezorgdatum", kop "Bezorggegevens wijzigen"; het POST-veld blijft `pickup_date`, de service (`update_pickup_date`) schakelt op `fulfilment_type` en schrijft dan `delivery_date` + herberekent `production_date`. Zelfde bewaking als afhaal (gesloten dag, productie-cap, mail-bevestig-modal); de datum-gewijzigd-mail en audit-log zeggen dan "bezorgdatum". Toonbank-orders krijgen geen kaart.
- **Betaalkaart** (`detail/_overzicht_payment_card.html`): bij online betaling "Betaald via Mollie" + "Nog bij te betalen" (rood). `paid_payment` uit de view-context (geen query), `payment_difference` één keer via `{% with %}`, gegate op een betaalde Mollie-payment.
- **Annulering/refund-notitie** (`detail/_cancellation_note.html`): rode notitie onder de banner bij cancelled/refunded met reden + refund-moment.
- **Statushistorie** (`detail/_status_logs.html`, in de Logs-tab): OrderStatusLog-tijdlijn (tijd, oud->nieuw via `status_label`, medewerker of bron, reden).

## Waar leeft de code
- Templates: `templates/orders/order_detail.html` + partials in `templates/orders/detail/`.
- CSS: nieuwe styling landt in `static/css/backoffice/_order_detail_cohesie.css` (geladen NA `_order_detail_layout.css` in `templates/base.html`). Het oudere `_order_detail_layout.css` (baseline 898) mag in-place gefixt worden zolang het bestand netto onder de baseline blijft (de mobiele `.order-line-row`-grid is daar gefixt, file naar 843). De globale `_cards.css` wordt NIET aangepast (raakt andere pagina's).
- View: `orders/views/order_detail.py`. De detail-queryset is geëxtraheerd naar `orders/views/order_detail_query.py` (`order_detail_queryset()`) met `Prefetch("status_logs", select_related("actor"))` zodat de statushistorie geen N+1 geeft én de view onder zijn size-budget blijft.

- Status-/betaalcontext: `orders/services/order_detail_context.py::build_order_detail_status` gebruikt de bestaande status-track en refundberekening, met geprefetchte betalingen en statushistorie. De gezien-write blijft in de view vóór GET/POST en Form-validatie.

- Leescontext: dezelfde contextmodule laadt splitlogs, mailstatus, afhaallocaties, slotopties en splitindex met expliciete tenant/order. Splitlogs en locaties blijven querysets; mailstatus en slotopties worden direct geladen. Auditlogs, retouren, verzending en herhaalvoorwaarden behouden hun bestaande helpers.

## Hoe testen
- `python manage.py test orders.tests_order_detail_cohesie orders.tests_order_detail_ui orders.tests_order_detail_action_bar orders.tests_order_detail_contract orders.tests_services_order_detail_context --keepdb`
- `tests_order_detail_cohesie.py`: toolbar, add-line, regel-detail, info-kaart, betaal-uitsplitsing, annulering-notitie, statushistorie (incl. `test_history_no_n_plus_one`).
- Query-budget: `OrderDetailRenderTests.test_order_detail_query_budget` (`tests_order_detail_ui.py`, plafond 39) is het N+1-vangnet voor de hele pagina.
- Render-check verplicht in de browser tegen het anker, inclusief DevTools mobiel-view op 375px (zie `docs/WERKWIJZE.md` DoD).

## Mobiel
Sluit aan op de DoD 375px-render-check. Regels staan in `_order_detail_cohesie.css` (kop/tabbar) en `_order_detail_layout.css` (bestelregels).

- **Kop/tabbar (`<= 768px`)**: de toolbar-divider is verborgen (de toolbar wrapt naar een eigen rij, een verticale divider zou als los streepje achterblijven); de titel is 20px zodat "Bestelling #<nummer>" op één regel past; het bestelnummer (`page-title__num`) breekt niet op de interne koppeltekens; de status-pill zakt naar een eigen regel onder de titel; en er staat een volle-breedte streep direct onder de tabs (zoals de tabbar-onderlijn op desktop, die op mobiel onder de gewrapte toolbar zou vallen).
- **Bestelregels (`<= 640px`)**: vaste meta-kolommen (stukprijs/aantal) i.p.v. drie items in dezelfde `grid-area`, zodat prijs/aantal/totaal niet overlappen en over alle regels uitlijnen (chips op een regel duwen het aantal niet meer opzij).

## Niet doen
- Geen globale `_cards.css` aanpassen voor deze pagina (raakt andere pagina's).
- Geen logica/queries direct in `order_detail.py` zetten (op baseline); query-relaties horen in `order_detail_query.py`.
- Cohesie-tests in `tests_order_detail_cohesie.py` houden, niet in `tests_order_detail_action_bar.py` (die staat dicht bij de 400-regelgrens).
- Geen template-conditionals wijzigen voor pure styling.
- Niet vertrouwen op `badge--*`-classes voor kleur op de detailpagina: `orders-list.css` is daar niet geladen, herstijl expliciet in `_order_detail_cohesie.css`.
