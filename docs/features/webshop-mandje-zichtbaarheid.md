# Feature: webshop-mandje (zichtbaarheid en houdbaarheid)

Het webshop-mandje leeft client-side in `localStorage` onder de sleutel `cart`. Twee eigenschappen daarvan zorgden samen voor verwarring bij echte klanten: het mandje was op elke pagina zichtbaar, en het verliep nooit. Een klant die vorige week een zondagsbrood in het mandje legde, kreeg dat mandje daarna overal open te zien, met een afhaaldatum die allang voorbij was.

## Wat

**Zichtbaarheid: opt-in in plaats van opt-out.** De mandje-knop in de header en de mandje-zijbalk verschijnen alleen op de winkelpagina's:

| Pagina | Mandje-knop | Zijbalk |
|---|---|---|
| Assortiment | ja | ja |
| Productdetail | ja | n.v.t. |
| Afrekenen | ja | ja (eigen sticky bar) |
| Al het andere (homepage, bestel-startpagina, orderstatus, accountpagina's, ophaalpunt, 404) | nee | nee |

**Houdbaarheid: 48 uur na de laatste wijziging.** Bij elke wijziging wordt een tijdstempel weggeschreven (`cart_saved_at`). Bij het laden van een pagina wordt een mandje dat 48 uur niet is aangeraakt opgeruimd. De klok loopt opnieuw bij elke wijziging: wie na 47 uur nog een brood toevoegt, heeft weer 48 uur. Uitzondering: staat er een open order uit Mollie (`open_order` in localStorage), dan verloopt het mandje niet (hooguit 30 dagen na het bestellen); het hoort bij die order en de server beslist (`cart-expiry.js`, zie `checkout-post.md`, punt 5).

## Waarom

De productowner, 30 aug 2026, uit de bakkerij: "ze hebben een zondagsbrood in hun mandje gegooid vorige week en dat staat er nog in en dan loggen ze in en dan staat dat mandje open en dan raken ze in de war."

De zijbalk in `webshop/base.html` was bovendien een oude kopie die op geen enkele gewenste plek gebruikt werd: het assortiment heeft zijn eigen zijbalk (met beschikbaarheids-conflicten) en afrekenen vervangt de hele layout. Die default lekte dus alleen naar pagina's waar hij niet hoorde. Met opt-out erft elke nieuwe pagina het lek opnieuw; met opt-in erft elke nieuwe pagina de rustige variant.

## Waar de code leeft

- `templates/webshop/base.html`: `{% block header_cart %}` en `{% block page_sidebar %}` zijn allebei leeg, net als het al bestaande `sticky_bar`. Laadt `cart-expiry.js` synchroon en vóór Alpine, zodat een verlopen mandje al opgeruimd is voordat de componenten het lezen.
- `templates/webshop/includes/_header_cart.html`: de mandje-knop met teller. Wordt alleen ingeladen door `products.html`, `product_detail.html` en `checkout.html`.
- `static/js/webshop/cart-expiry.js`: de houdbaarheid. IIFE die `window.CartExpiry` zet (`isStale`, `touch`, `sweep`). Luistert op `cart-updated` voor het tijdstempel en ruimt op bij page-load en `pageshow`.

Het tijdstempel werkt zonder dat de schrijvers ervan weten: elke plek die het mandje wegschrijft dispatcht al een `cart-updated`-event (`products-page.js`, `checkout.js`, `reorder.js` en de `saveCart()`-functies in de Alpine-componenten). Eén listener dekt ze allemaal. Voeg je een nieuwe schrijfplek toe, dispatch dan dat event, anders veroudert het mandje ten onrechte.

## Bewuste keuzes in de houdbaarheid

- **Een mandje zonder tijdstempel geldt als oud en gaat weg.** Bij de eerste keer laden na deploy verdwijnen daarmee alle bestaande mandjes, want die hebben nog geen stempel. Dat is precies de bedoeling: die onbekend oude mandjes zijn de mandjes die de verwarring veroorzaken.
- **Een tijdstempel in de toekomst bewaart het mandje.** Een klant met een verzette klok heeft geen oud mandje, en stilletjes het mandje van een actieve klant wissen is erger dan het te lang bewaren.
- **Opruimen bij page-load en `pageshow`, niet op een timer of bij tab-focus.** Zo valt een mandje nooit weg onder de handen van iemand die op dat moment aan het afrekenen is. `pageshow` dekt de terugkeer uit de bfcache, het geval van de tab die dagen open bleef staan op een telefoon.

## Hoe testen

- Python: `shop.tests.CartVisibilityTest` (`python manage.py test shop`) borgt dat de mandje-knop op assortiment en afrekenen staat en op homepage en bestel-startpagina niet.
- JS-unit: `tests-browser/unit/cart-expiry.spec.js` (`npm run test:browser:unit`) dekt de grenzen van `isStale` (47 uur blijft, 49 uur verloopt, geen stempel verloopt, toekomst blijft) en het opruimen bij laden. Vereist `node_modules`, die niet in elke worktree staan.
- Handmatig: op het assortiment een product in het mandje leggen, in de console `localStorage.setItem('cart_saved_at', String(Date.now() - 49*3600*1000))`, pagina verversen. Het mandje hoort weg te zijn.

## Wat NIET doen

- Geen mandje-markup rechtstreeks in `base.html` terugzetten. Wil een nieuwe pagina het mandje tonen, dan vult die pagina `header_cart` en `page_sidebar`.
- Geen houdbaarheidscheck per leesplek verspreiden. Het mandje wordt op veel plekken gelezen; de check hoort op één plek te blijven, vóór Alpine.
- De 48 uur niet stilzwijgend oprekken tot "een week". Dat is precies de klacht die deze feature oplost.
