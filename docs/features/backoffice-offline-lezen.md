# Backoffice offline lezen

**Status:** live sinds v2.154.0, per bakkerij aan te zetten. Getoetst op de featureserver in Chromium en
WebKit. Aan voor de eerste bakkerij sinds 19 nov 2026. Niet getoetst op een echte iPad.

## Wat het doet

Valt internet of de MadeFlow-server weg, dan blijven **bestellingen** en de
**bakplanning** (productiematrix) leesbaar in de backoffice, tot zeven dagen lang. Onderaan
staat een oranje balk: "Geen verbinding met MadeFlow. Je ziet de bewaarde stand van
<tijd>. Wijzigen kan pas als je weer online bent." Andere pagina's tonen offline een
korte uitleg met links naar wat wel bewaard is. Wijzigen kan offline niet.

Per bakkerij aan of uit (`Tenant.offline_lezen_enabled`, Django admin > Offline werken).
Standaard uit.

## Waarom het bestaat

Eerste bruikbare plak van `docs/plans/PLAN_BACKOFFICE_OFFLINE.md`: lezen in plaats van
het volledige offline schrijven met journal, lease en ontvangst (de pakketten uit
`docs/research/backoffice-offline/BESLUIT.md`). De bakker moet bij een storing kunnen
zien wat er gebakken en meegegeven moet worden.

## Hoe het werkt

- `core/views_offline.py` serveert `/offline-sw.js`. Gate aan en ingelogd: het werkende
  script uit `templates/backoffice/offline/sw.js`. Anders: `sw_opruimen.js`, dat de kopie
  wist en de worker afmeldt. Nooit uit de HTTP-cache.
- De service worker werkt **netwerk eerst** (maximaal 6 seconden geduld). Elk geslaagd
  antwoord op `/`, `/orders/...` en `/production/...` wordt bewaard met een tijdstempel;
  statische bestanden worden ook bewaard. Lukt het netwerk niet, dan komt de bewaarde
  kopie. Inlog-, account-, admin-, platform- en kassapaden worden nooit bewaard.
- Na elke paginalading met verbinding haalt de worker `/`, `/orders/` en `/production/`
  op de achtergrond op, zodat die ook zonder eerder bezoek bewaard zijn. De lijst met
  bestellingen zelf komt uit `/orders/api/list/` en wordt bewaard zodra de lijst online
  één keer geladen is (met dezelfde filters).
- `static/js/offline-lezen.js` registreert de worker als `<body data-offline-sw>` er staat
  (gate aan, ingelogd) en toont de balk. Zonder dat attribuut meldt het een eerdere worker af
  en wist het de kopie.

## Wissen van de kopie

- Uitloggen: de worker wist bij de POST op `/logout/`, de pagina ook.
- Verlopen sessie: een redirect naar `/login/` of `/account/2fa/` wist de kopie.
- Ouder dan zeven dagen: wordt niet meer getoond en verwijderd.
- Gate uit: bij het volgende bezoek komt het opruimscript.
- Nieuwe scriptversie (`OFFLINE_SW_VERSIE`): oude caches worden gewist.

## Grenzen (bewust)

- Alleen lezen. Offline een bestelling wijzigen geeft een netwerkfout zoals nu.
- De kopie staat onversleuteld in de browseropslag van dat apparaat (Cache Storage).
  Versleuteling en een getekende toegangsduur zijn pakket 2 uit het besluit.
- Een filtercombinatie in de bestellingenlijst die online nooit geladen is, is offline
  niet beschikbaar.
- Safari/iPad niet op een echt apparaat getoetst.

## Testen

- `core/tests_offline_lezen.py`: gate, script, opruimscript, uitgelogd, paginahaak.
- Handmatig (lokaal, 18 nov 2026, Chromium): inloggen, bestellingen en productie openen,
  server stoppen. Bestellingen en matrix blijven zichtbaar met balk en tijd, `/customers/`
  toont de offline-uitleg. Uitloggen laat geen `mf-offline-*` cache achter.
  Let op: `context.setOffline()` van Playwright raakt de service worker niet; stop de
  server om een echte storing na te bootsen.
