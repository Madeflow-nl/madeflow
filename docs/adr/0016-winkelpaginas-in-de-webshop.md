# ADR-0016: Winkelpagina's in de webshop

- **Status**: Geaccepteerd
- **Datum**: 2026-11-07
- **Context**: `docs/plans/PLAN_PRODUCTPAGINA_IN_DE_WEBSHOP.md`; vault `product/webshop/winkelpagina-en-webshop-een-winkel.md` (productowner koos b, 7 nov).

## Context

ADR-0015 zette de winkelpagina's van een bestelmodule-winkel op het hoofddomein
(korenschoof.example/winkel/...) via een reverse proxy, en liet het mandje op het bestel-domein.
In de praktijk voelt dat als twee winkels: de pagina heeft een eigen kop zonder mandje, en
"In het mandje" stuurt de klant naar `bestellen.<domein>/assortiment/?product=`, waar hetzelfde
product nog een keer openschuift. Bij brood landt de klant eerst op de dagkeuze en ziet het
product niet meer.

De oorzaak is technisch hard: het mandje staat in `localStorage` van het bestel-domein
(`static/js/webshop/products-page.js`, `addToCart`). Een pagina op een andere origin kan daar
niet bij, en de proxy laat bewust alleen GET zonder cookies door.

De pagina's staan sinds 3-4 nov live. Verhuizen kost nu bijna geen opgebouwde vindbaarheid.
Google Merchant Center accepteert productlinks op het subdomein onder de claim van het
hoofddomein: een testproduct met een link naar bestellen.korenschoof.example kreeg op 7 nov geen
"Mismatched domains".

## Beslissing

1. De winkelpagina's van een bestelmodule-winkel kunnen op het bestel-domein staan, in het
   jasje van de webshop (kop met zoekbalk, vast mandje, voet). "In mandje" werkt op de pagina
   zelf met dezelfde mandje-code als de webshop.
2. Een tenantschakelaar `winkel_op_hoofddomein` (default aan = ADR-0015-gedrag) bepaalt het.
   Uit maakt `publiek_domein()` leeg, zodat canonical, feed, sitemap, IndexNow, robots.txt en
   de 301 in één keer naar het bestel-domein wijzen. Er is geen tweede bron.
3. Het jasje volgt dezelfde regel: op het webshopdomein het webshopjasje, via de proxy het
   thema-jasje. Tenants zonder bestelmodule hebben hun pagina's al op het webshopdomein en
   krijgen dus ook het webshopjasje.
4. De website van de bakkerij stuurt de oude `/winkel/`-adressen met een 301 naar hetzelfde
   pad op het bestel-domein. Een 301 van een oud naar een nieuw adres is volgens Google
   toegestaan; een mens doorsturen en de crawler iets anders tonen niet.
5. Volgorde, zodat er nooit een lus ontstaat (website en webshop sturen elkaar met een 301 door):
   omschakelen = eerst de schakelaar uit, dan de website-301. Een verzoek dat in de tussentijd nog
   via de proxy komt, krijgt van MadeFlow een 301 naar het bestel-domein. Terugweg = eerst de
   proxy op de website terug, dan de schakelaar aan. Beide 301's hebben een browsercache van een
   uur (`Cache-Control: public, max-age=3600`), zodat een onthouden oude 301 na de terugweg vanzelf
   verloopt. De link in de quick view is absoluut op het domein waar de pagina staat, zodat een
   browser vóór de omschakeling geen 301 van het bestel-domein onthoudt (koude blik 7 nov).
   Uitzondering: een browser die sinds 3-4 nov zelf bestellen.<domein>/winkel/... opende, heeft
   de oude 301 van vóór deze wijziging (zonder cachegrens) mogelijk bewaard en kan op dat adres
   een lus zien tot de cache gewist is. Testen dus in een privévenster.

## Alternatieven overwogen

1. **Tussenweg: winkelpagina op het hoofddomein in een webshopachtig jasje.** Afgewezen omdat
   het mandje dan nog steeds op een andere origin staat; de klant blijft een adreswissel zien.
2. **De hele webshop op het hoofddomein via de proxy.** Afgewezen omdat dan cookies, POST,
   Mollie en inloggen door de gateway moeten: weken werk op het geldpad en ADR-0015 punt 2
   (alleen GET zonder cookies) moet eraf.
3. **Een mandje over twee origins (iframe of postMessage).** Afgewezen: kwetsbaar in Safari
   (opslagpartitionering) en overbodig zodra pagina en mandje op één origin staan.

## Gevolgen

- ADR-0015 blijft gelden voor de proxy zelf en is de terugweg; voor Korenschoof is het niet meer de standaard.
- `hosting_mode` blijft ongemoeid: die stuurt ook de website-routering (`core/hostnames.py`).
- Merchant-feed-URL, Search Console-property en Bing moeten bij de omschakeling mee (productowner).
- Code: `shop/services/winkel_toegang.py`, `shop/views/seo.py`, `shop/views/winkel.py`.
