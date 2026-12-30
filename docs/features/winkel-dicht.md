# Winkel nog dicht (coming-soon-gate)

Een webshop kan volledig ingericht online staan terwijl klanten er nog niet in kunnen: de
bakker schaaft aan producten, prijzen en teksten in de echte omgeving en zet de deur op
opening-dag open. Eerste gebruiker: Graanwinkel De Halm (plan `docs/plans/…`,
besluiten van de productowner 9 okt 2026).

## Gedrag

`Tenant.winkel_dicht` (default `False`, dus elke bestaande winkel blijft open). Staat hij aan, dan
stuurt `shop.middleware_winkel_dicht.WinkelDichtMiddleware` elk verzoek op een webshop-host
(`request.urlconf == "shop.urls"`, ook de staging-spiegel `{slug}.madeflow.nl`) door naar
`https://{tenant.domain}/`, alleen bij de Bestelmodule (`hosting_mode = module`, winkel op
`bestellen.{domein}`; `gate_doel`). Voor Graanwinkel De Halm is dat de binnenkort-pagina op Cloudflare Pages
met het inschrijfformulier. Bij `full` is het domein de winkel zelf; doorverwijzen zou een lus
geven, dus daar de 503 hieronder. Backoffice en kassa merken niets; betaal-webhooks en
factuurbetaling blijven werken.

Tweede slot: `place_webshop_order` weigert in een dichte winkel elke bestelling zonder geldige
voorbeeldcookie (403 "Deze winkel is nog niet open."), ook via de backoffice-host
(`backoffice.{domein}/api/orders/`). De 404-pagina toont bij een dichte winkel geen producten.
Het token van de voorbeeldlink wordt weggepoetst in Sentry en de logs
(`core/sentry_filter.py` `_TOKEN_URL_PREFIXES`) en in het Caddy-accesslog (`Caddyfile`).

Een dichte winkel zonder extern doel (geen domein, of `full`) geeft een 503 met de pagina
"Binnenkort open" in de huisstijl van de tenant (`templates/webshop/winkel_dicht.html`: logo, één
paneel, stijl van de early-access-pagina's; noindex).

### Altijd open (allowlist, prefix op `request.path_info`)

| Prefix | Waarom |
|---|---|
| `/early-access/` | de inschrijflijst (aanmelden, bevestigen, privacy) |
| `/account/mail/afmelden/` | afmeldlinks in mails |
| `/api/payments/` | betaal-webhooks (Mollie, factuur, incasso, BTCPay) |
| `/betaal/` | factuurbetaalpagina uit mail en PDF |
| `/branding/` | huisstijl-CSS voor de pagina's hierboven |
| `/csp-report/` | browserrapporten |
| `/static/`, `/media/` | bestanden |
| `/robots.txt` | zoekmachines krijgen `Disallow: /` in plaats van een doorverwijzing |
| `/winkel-voorbeeld/` | de voorbeeldlink van de eigenaar (hieronder) |

Fail-closed: alles wat niet met zo'n prefix begint, gaat dicht.

### Zoekmachines

`shop.seo.is_indexable_shop_host` geeft `False` voor een dichte winkel; daardoor geven
`robots.txt` (`Disallow: /`) en de `noindex`-meta het in één keer goed.

## Voorbeeldlink (de eigenaar kijkt mee)

De sessie geldt per host (`SESSION_COOKIE_DOMAIN` niet gezet), dus ingelogd zijn op de backoffice
helpt op het shopdomein niet. Daarom een voorbeeldlink: `shop/services/winkel_voorbeeld.py`
`voorbeeld_url(tenant)` geeft `https://{shopdomein}/winkel-voorbeeld/<token>/`; het token is
`signing.dumps` met salt `winkel-voorbeeld`, scope, tenant en `Tenant.winkel_voorbeeld_versie`.
De route (`shop/views/winkel_voorbeeld.py`) controleert het token en zet het als cookie
`winkel_voorbeeld` (Secure, HttpOnly, SameSite=Lax, host-only, 30 dagen), daarna door naar het
assortiment. De gate laat een geldige cookie door. Een ongeldig, verlopen of ander-tenant-token
geeft 404 zonder cookie. `winkel_voorbeeld_versie` ophogen trekt alle eerdere links en cookies
in. Er ontstaat geen sessie of login, dus geen regel in `tests/auth_entrypoints.json`.

## Bediening: kaart in de backoffice

Instellingen, Bestelproces, kaart "Winkel nog dicht" (`templates/settings/_card_winkel_dicht.html`,
eigen formulier boven het bestelproces-formulier; route `orders:winkel_dicht`,
`orders/views_settings_winkel_dicht.py`, `core/forms_winkel_dicht.py`). Alleen de eigenaar.
Dicht: tekst waar bezoekers heen gaan, de voorbeeldlink met "Kopieer voorbeeldlink", "Zet de winkel
open" en "Nieuwe link maken" (oude link vervalt). Open: "Zet de winkel dicht".

De kaart staat er alleen bij een dichte winkel of een winkel zonder ooit een bestelling
(`winkel_dicht_kaart`): een draaiende winkel kan zo niet per ongeluk dicht. Het platform kan het
altijd via de Django-admin (fieldset "Winkel nog dicht"). Elke wijziging komt in de audit trail:
`winkel_dicht_gezet`, `winkel_geopend`, `winkel_voorbeeldlink_vernieuwd`.

Tests: `shop/tests_winkel_dicht.py`, `shop/tests_services_winkel_voorbeeld.py`,
`core/tests_forms_winkel_dicht.py`.

## Verhuisd naar een andere webshop

Plan: `docs/plans/…`. Gaat een winkel op in een andere webshop
(Graanwinkel De Halm in Korenschoof, nov 2026), dan staat op de tenant `verhuisd_naar` (de nieuwe
webshop) en `verhuis_kaart` (oud pad naar nieuw pad, gemaakt door
`copy_tenant_content --samenvoegen --kaart-voor <slug>`). Dat gaat vóór de dicht-gate:

- Elke webshoppagina (`shop.urls` en `shop.urls_website`) geeft een **301** naar dezelfde plek in
  de nieuwe webshop: `/product/<oud>/` en `/assortiment/?product=<oud>` naar het nieuwe product,
  `?categorie=<oude-slug>` naar de nieuwe categorie, al het andere naar de deur
  "Meel & bakspullen" (`/bestellen/deur/post/`). Ook product en categorie gaan door die deur
  (`/bestellen/deur/post/?product=<nieuw>` of `?categorie=<slug>`, gelezen via `DeurQueryForm`),
  zodat de bezoeker niet zonder gekozen deur in de winkel staat. Een actiecode (`?code=`, alleen letters, cijfers,
  `-` en `_`) gaat mee.
- Open blijft wat een klant met een lopende bestelling nodig heeft (`OPEN_NA_VERHUIZING` in
  `shop/services/verhuizing.py`): status, herroepen, betalen, de API (betaal-webhooks), account,
  early access, media en statische bestanden.
- Het doel komt altijd uit de tenant, nooit uit de request.
- Terugdraaien: `verhuisd_naar` leeg maken.

Tests: `shop/tests_twee_deuren_verhuizing.py` (`VerhuisDoelTests`).
