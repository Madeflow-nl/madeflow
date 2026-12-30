# Twee deuren: brood ophalen of meel en bakspullen thuis

## Wat het doet
Een bakker die zowel afhalen als post verkoopt, laat de klant bij de ingang kiezen wat hij wil:
**Brood** (afhaalpunt en bakdag, deegpotten zoals altijd, meel en bakspullen gaan mee) of
**Meel & bakspullen** (afhalen of thuisbezorgd per post, zonder brood). Achter Brood staat de
afhandeling vast; achter Meel & bakspullen biedt de checkout Bezorgen eerst en Afhalen ernaast
(productowner 1 nov 2026).

## Waarom het bestaat
Brood heeft een dag en een plek nodig, post niet; in één mandje bijten die elkaar. Een proef op
feature (31 okt 2026) liet zien dat bezorgen het verse brood gewoon per PostNL meestuurde. De deur
bepaalt de afhandeling, niet het mandje. Plan: `docs/plans/…`;
ontwerp goedgekeurd door de productowner op 31 okt 2026 (mensen lezen niet: deuren met grote foto).

## Wanneer staan de deuren aan
Alleen als de klant echt beide routes heeft: `get_effective_fulfilment_mode == pickup_and_delivery`
én bij bezorgen geen dag (`get_effective_bezorgdag_kiezen` uit). Horeca met een bezorgdag ziet nooit
deuren. Geen aparte instelling: het volgt de bestaande cascade (`shop/services/deur.py deuren_aan`).

## Hoe het werkt
- Ingang `order_landing`: deurenblok (`templates/webshop/includes/_deuren.html`) met per deur een
  productfoto (`deur_fotos`: eerste brood en eerste meel met foto). Telefoon: liggende kaarten.
- `/bestellen/deur/<ophalen|post>/` (`kies_deur`) zet de deur in de sessie (`webshop_deur`).
  Ophalen gaat naar dag en afhaalpunt, post direct naar de winkel. `?code=` gaat mee. Elke
  particulier (ingelogd of niet) ziet de deuren bij elk nieuw bezoek; de keuze geldt alleen voor
  de sessie (productowner 1 nov 2026: geen overslaan voor vaste broodklanten).
- De ingang toont altijd eerst de deuren, ook na een eerdere keuze in dezelfde sessie (productowner 1 nov
  2026: "brood of bakspullen"). Alleen direct na de deur Brood (`/bestellen/start/?brood=1`)
  volgen afhaalpunt en dag. `?kies=1` toont ze altijd.
- Bestellen vanaf een winkelpagina (`/winkel/<slug>/`, knop "In het mandje"):
  `winkel_bestellink` in `shop/services/deur.py`. Brood (`niet_per_post`) gaat door de deur Brood
  met `?product=`; de ingang geeft het via `data-product` door aan de dagkeuze, waarna het
  assortiment dat brood opent. Al het andere gaat door de postdeur met `?product=` en de op de
  winkelpagina gekozen zak (`&variant=`); het productpaneel opent met die zak gekozen. Zonder
  deuren direct `/assortiment/?product=`. Daarvoor vroeg de knop opnieuw om deur, dag en zak
  (productowner 4 nov 2026).
- Kale hoofdpagina (`/` op bestellen, startpagina uit): met deuren aan naar de ingang
  (`pages/views.py`, `deuren_voor_bezoeker`), niet naar `/assortiment/?browse=1` (gemengde
  winkel zonder deur, bug 1 nov 2026).
- Winkel (`products`): de deur bepaalt `fulfilment_mode` (`modus_voor_deur`). Oude links met
  `?date=` of `?reorder=` gaan altijd naar ophalen.
  - Deur Brood: de eerste broodcategorie staat open als raster bovenaan (`winkel-open`,
    `open_categorie_ids`), de rest volgt als rijen.
    Bovenaan de kaart "Alleen meel of bakspullen?" met meelfoto en knop naar de postdeur,
    gelijk aan de broodkaart achter de postdeur (productowner 1 nov 2026).
  - Deur post: catalogus en categorieën zonder `niet_per_post`; bovenaan de kaart
    "Brood bestellen? Vers brood kun je alleen afhalen." (`_deurbalk.html`); brood dat nog in het
    mandje zat gaat eruit met een melding (`static/js/webshop/deur-post.js`).
- Checkout en `checkout-config` volgen de deur (`effectieve_modus`): Brood = alleen afhalen;
  post = beide, met Bezorgen eerst (`_bezorgen_eerst`). De winkel zelf blijft achter de postdeur
  een postwinkel (`winkel_modus`, geen datumbalk). De server weigert brood per post toch altijd
  (`verzenden-per-post.md`, "Vers brood niet per post").

## Waar de code leeft
`shop/services/deur.py`, `shop/views/order_landing.py`, `shop/views/checkout.py`,
`api/views/webshop_catalog.py`, `api/views/webshop_dates.py`, templates `_deuren.html`,
`_deurbalk.html`, `order_landing.html`, `products.html`, CSS `static/webshop/css/pages/_deuren.css`,
JS `deur-post.js`, `winkel-rijen.js` (open categorie).

## Tests
`shop/tests_twee_deuren_verhuizing.py` (`DeurServiceTests`).
