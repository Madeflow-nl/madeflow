# ADR-0015: Winkelpagina's op het hoofddomein via een reverse proxy

- **Status**: Geaccepteerd, deels vervangen door ADR-0016 (winkelpagina's in de webshop)
- **Datum**: 2026-11-02
- **Context**: `docs/plans/…`, besluit 1 (productowner, checkplan "1a").

## Context

Een bestelmodule-winkel (`hosting_mode == "module"`, zoals Korenschoof) heeft een eigen
website op het hoofddomein (korenschoof.example, een statische site achter Caddy) en de webshop van
MadeFlow op `bestellen.<domein>`. De productpagina's moeten vindbaar zijn op het hoofddomein,
omdat dat het merk en de geschiedenis van de bakkerij draagt, en ze moeten automatisch
bijwerken als de bakker iets in de backoffice wijzigt. De statische site wordt bij elke deploy
in een Docker-image gebakken, dus levende inhoud kan daar niet uit komen.

## Beslissing

1. MadeFlow rendert `/winkel/...` (en later `/recepten/...`) en de website van de bakkerij
   stuurt die paden met een reverse proxy door, op hetzelfde pad. MadeFlow kent geen padprefix.
2. De proxy zet de Host op het bestel-domein en stuurt een geheime header `X-Website-Proxy`
   mee (waarde uit SOPS, setting `WINKEL_PROXY_TOKEN`). MadeFlow vergelijkt in constante tijd
   (`hmac.compare_digest`). Aanvulling 2 nov (productowner, "1a"): de website gaat via de bestaande
   private cadeaugateway (`:8090`, intern docker-netwerk). Die gateway zet de header zelf uit
   de MadeFlow-SOPS; de website kent het geheim niet en het verkeer komt niet op internet.
3. Zonder geldige header op het bestel-domein volgt een 301 naar hetzelfde pad op het
   hoofddomein; zonder ingesteld geheim altijd (fail-closed). Zo staat elke pagina op één
   adres en is een `noindex` op het bestel-domein niet nodig (die zou via de proxy ook op het
   hoofddomein verschijnen).
4. Het doel van de 301 en de canonical komen alleen uit de tenant (`tenant.domain`), nooit uit
   de request.
5. Tenants zonder bestelmodule krijgen de pagina's gewoon op hun eigen webshopdomein.

## Gevolgen

- De website (`eigen-website/Caddyfile`) stuurt `/winkel/` door naar de gateway; de gateway
  (`Caddyfile`, blok `:8090`, `@winkel_routes`) laat alleen GET en HEAD door, zonder cookies
  of bezoeker-IP, en stuurt niets door als het geheim ontbreekt. De publieke ingang gooit een
  binnenkomende `X-Website-Proxy` weg.
- Elke deploy van MadeFlow werkt de pagina's direct bij; de statische site hoeft niet mee.
- Een request op het bestel-domein met een verkeerde of ontbrekende header ziet nooit de
  pagina, alleen de 301.
- Assets en de bestelflow blijven op het bestel-domein: via de proxy maakt MadeFlow die links
  absoluut en zet het een CSP die het bestel-domein toestaat. Zo hoeft de website alleen
  `/winkel/` door te sturen en botst niets met haar eigen `/static/`.
- Code: `shop/services/winkel_toegang.py`, tests in `shop/tests_services_winkel_toegang.py`.
