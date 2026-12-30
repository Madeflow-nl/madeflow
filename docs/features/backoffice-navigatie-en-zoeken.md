# Backoffice: navigatie en zoeken

Plan: `docs/plans/PLAN_BACKOFFICE_OPRUIMEN.md`. Dit document groeit per commit mee; secties die nog niet gebouwd zijn staan als "volgt".

## Zoeken in bestellingen

### Wat het doet
Het zoekveld boven de bestellijst kijkt door alle periodes, niet alleen de gekozen week. Het zoekt op bestelnummer, naam en bedrijf, en op e-mail en telefoon van de bestelling en van de klant. Telefoon is ongevoelig voor schrijfwijze: `0612345678`, `06-12 34 56 78` en `+31 6 12345678` vinden elkaar (vanaf 3 cijfers).

### Waarom het bestaat
Aan de balie of aan de telefoon zoek je een bestelling op naam of nummer zonder te weten in welke week hij valt. Voorheen gaf "Jansen" niets als de bestelling vorige maand was (productowner, 29 nov 2026: "zoeken kijkt altijd door alle periodes; de weekfilter is voor het bekijken").

### Waar de code leeft
- `orders/services/order_zoeken.py` -> `filter_op_zoekterm(orders, tekst)`: de enige zoekregel voor bestellingen. Gebruikt door de bestellijst (`orders/services/order_list_context.py`) en de AI-assistent (`api/services/agent_lezen.py`).
- `core/phone.py` -> `telefoon_cijfers(veld)`: database-expressie zonder scheidingstekens, gedeeld met de klant-autocomplete (`customers/views/detail.py`).
- Periode, twee lagen: `static/js/orders-list.js` stuurt tijdens zoeken geen datums mee; `orders/views/order_list_api.py` laat bij een zoekterm het standaard weekvenster vallen (zelfde uitzondering als de "wacht op actie"-filters). Expliciet meegegeven `from`/`to` blijven op de server gelden.

### Hoe je het test
`orders/tests_services_order_zoeken.py` (alle periodes, e-mail, telefoon in vier schrijfwijzen, andere bakkerij niet vindbaar, vast aantal queries, AI-assistent zoekt hetzelfde).

### Wat je hier niet moet doen
- Geen tweede zoekregel voor bestellingen ergens anders bouwen; breid `filter_op_zoekterm` uit.
- Tijdens het zoeken tellen de tab-aantallen (Alle, Nieuw, Opmerkingen) over alle periodes; dat is bewust.

## Zijbalk

### Wat het doet
Indeling (productowner, 29 nov 2026): bovenaan de knop "+ Nieuwe bestelling"; dan drie groepen, Vandaag (Bestellingen, Productie, Winkelvoorraad, alleen als `winkelvoorraad_aan` aan staat), Assortiment (Producten, Recepten, Ingrediënten, Leveringen) en Klanten & geld (Klanten, Facturen, Rapportage); onderaan de voet met Webshop openen, Kassa openen (nieuw tabblad) en Instellingen, gevolgd door Support en je naam. Herhalingen staat niet meer in de zijbalk maar is een tab onder Bestellingen; op die pagina's is Bestellingen actief.

De zijbalk komt uit één lijst in Python in plaats van met de hand in `templates/base.html`. Per item staat vast: label, adres, vanaf welk rolniveau het zichtbaar is (kassa 10, medewerker 20, bakker 30, eigenaar 40), welke badge erbij hoort en wanneer het item actief is. Op elke pagina is hooguit één item actief (voorheen waren op Rapportage ook Bestellingen actief).

### Waar de code leeft
- `core/navigatie.py` -> `KNOP`, `ZIJBALK` (groepen), `VOET` en `zijbalk_voor(staff_level, resolver_match, tenant)`; `alle_paginas()` voor de zoekbalk.
- CSS: `.sidebar-actie`, `.sidebar-voet`, `.sidebar-link-voet` in `static/css/main.css` (sectie Sidebar).
- `core/templatetags/navigatie_tags.py` -> `{% zijbalk_menu as groepen %}`: zet badgewaarden uit `core.context_processors.sidebar_counts` erbij. Een template-tag en geen context processor, zodat de webshop er geen werk van heeft.
- `templates/components/sidebar_nav.html` rendert; `templates/base.html` includeert hem.
- Rollen in de lijst zijn alleen zichtbaarheid; elke view bewaakt zelf zijn rol.

### Hoe je het test
`core/tests_navigatie.py` (items per rol, vijftien voor de eigenaar, externe links in een nieuw tabblad, precies één actief item), plus de bestaande zijbalktests (`core/tests_language_zijbalk.py`, `core/tests_schakelaars_agenda_bio.py`, `core/tests_sidebar_voornaam.py`).

### Wat je hier niet moet doen
- Geen links meer met de hand in `base.html` zetten; voeg ze toe aan `ZIJBALK`.
- De class `sidebar-link` niet hernoemen: de demo-rondleiding klikt erop (`demo_tour/static/js/demo-guide.js`).


## Instellingen

### Mollie-sleutel opslaan (één pad)
`payments/services_mollie_sleutel.py` -> `sla_mollie_sleutel_op(tenant, sleutel, actor=..., logactie=...)` is het enige pad waarlangs `tenant.mollie_api_key` wordt gezet: alleen een actieve eigenaar (of platformbeheerder), alleen een sleutel die Mollie live aanneemt (`payments.services.verify_mollie_api_key`), bij weigering blijft een bestaande sleutel staan, en de sleutel komt niet in het activiteitenlog. Twee ingangen gebruiken hem: de onboarding (`onboarding/views/api.py` `mollie_key_save`, logactie `onboarding_mollie_key_set`) en de kaart "Mollie koppelen" op Instellingen > Betalingen (`payments/views_settings.py` `_mollie_key_save`, logactie `mollie_sleutel_ingesteld`).

### Kaart "Mollie koppelen" (tab Betalingen)
Altijd zichtbaar voor de eigenaar, ook zonder eigen sleutel (productowner, 29 nov 2026), zodat een bakkerij die de onboarding oversloeg toch kan koppelen. Toont gekoppeld/niet gekoppeld en, met sleutel, live of test plus de laatste vier tekens; de sleutel zelf komt nooit in de pagina. Template `templates/settings/_card_mollie_sleutel.html`; vorm-check `onboarding.forms.MollieKeyForm`. De kaart "Mollie-uitbetalingen" (OAuth) blijft alleen zichtbaar met eigen sleutel. Tests: `payments/tests_settings_mollie_sleutel.py`. Tests: `payments/tests_services_mollie_sleutel.py`, `onboarding/tests/test_mollie_key.py`.

### Platformblok alleen voor MadeFlow
Het blok "Platform instellingen" op de tab Bedrijf (domein, alleen lezen, met de contactregel voor domeinwijzigingen) ziet alleen een superuser: `core/views_settings_bedrijf.py` zet `toon_platformblok`, `templates/settings/_tab_bedrijf.html` toont het blok alleen dan. De kaart "Agent-toegang (MCP)" op Koppelingen blijft voor de eigenaar: bakkers maken daar zelf sleutels voor hun AI-assistent; de naam staat vast in `docs/research/meertaligheid/begrippen.md`. Tests: `core/tests_support.py` (DomeinHintSupportadresTests), `core/tests_language_instellingen_bedrijf.py`.

### Zes groepen (COMMIT_16)
`SETTINGS_SIDEBAR` in `core/views_settings_base.py` heeft zes groepen per vraag van de bakker: Webshop & website, Bestellen & ophalen, Betalen & factureren (Betalingen, Facturatie, Boekhouding), Kassa & printers (Kassa, Bonprinters, Pakbon), Productie, Bedrijf & team. De slugs en dus de adressen `/settings/<slug>/` zijn ongewijzigd (er wijzen ~150 links naar). Gewone woorden: Sociale media (was Socials), Veelgestelde vragen (was FAQ), "Afhalen en bezorgen" / "Wat bied je aan" (was Fulfilment). De overbodige `min_role_level: 40` op vier tabs is weg; de router eist al de eigenaar. Bewust niet verhuisd: de kaart "Bitcoin-betalingen" op Boekhouding (dat is de tegenrekening in Moneybird, dus boekhouding) en Google Reviews op Bedrijf (onderdeel van het bedrijfsformulier). Tests: `core/tests_settings_groepen.py`.

### Betaalwijzes per klantgroep op Betalingen (COMMIT_16b)
De kaart "Betaalwijzes per klantgroep" staat op de tab Betalingen in een eigen formulier (`templates/settings/_card_betaalwijzes.html`, knop `betaalwijzes_form`). Opslaan: `payments.forms.KlantgroepBetaalwijzesForm` (vinkjes per eigen klantgroep) en `payments/services_betaalwijzes.py` `sla_betaalwijzes_op` (vaste volgorde, bitcoin alleen met `bitcoin_enabled`, niets aangevinkt = online betalen). Vroeger synchroniseerde elke opslag van Bestelproces deze vinkjes mee; die sync is weg, zodat opslaan op Bestelproces de betaalwijzes niet meer kan overschrijven. Tests: `payments/tests_services_betaalwijzes.py`, `payments/tests_forms.py`, `orders/tests_bestelproces_bitcoin.py`.

### Overzicht met zes tegels (COMMIT_17)
`/settings/` toont nu een overzicht in plaats van door te sturen naar Uitstraling: per groep een tegel met één regel uitleg en de tabs als knopjes (`core/views_settings.py` `_overzicht`, `templates/settings/overzicht.html`, CSS `static/css/backoffice/settings-overzicht.css`). Een stip "nog niet ingericht" staat alleen bij vier dingen (productowner, 29 nov 2026): Mollie niet gekoppeld, geen bonprinter, geen ophaallocatie, geen besteltijden (`core/services/instellingen_status.py` `open_punten`, hooguit twee queries). Op een tab-pagina staat "‹ Alle instellingen" terug naar het overzicht; op telefoon toont de tabstrook alleen de tabs van de eigen groep. Tests: `core/tests_services_instellingen_status.py`.

### Zoekveld over alle instellingen (COMMIT_18)
Bovenaan het overzicht staat "Zoek een instelling, bijvoorbeeld mollie". De index (`core/settings_index.py`) leest per tab de kaarttitels uit de templates (`templates/settings/_tab_<slug>.html` en de kaarten die die tab includeert): een nieuwe kaart is dus vanzelf vindbaar. Een treffer opent de tab met een tekstanker (`#:~:text=<titel>`), zodat de browser naar die kaart scrollt. Tabs van een uitgeschakelde module en de kaart "Platform instellingen" (behalve voor een superuser) staan er niet in. Zoeken gebeurt in de browser (`static/js/settings-zoeken.js`, Alpine-component `instellingenZoeken`): geen hoofdletters of accenten nodig, alle woorden moeten passen, hooguit acht treffers, pijltjes en Enter. Tests: `core/tests_settings_index.py`, `tests-browser/unit/settings-zoeken.spec.js`.

### Eén kaartvorm (COMMIT_19)
Binnen de instellingen staat de kaartkop in de gewone letter (600 15px `--font-ui`) in plaats van het koplettertype van de bakkerij, zodat hij ook met een handschriftletter leesbaar is (productowner, 29 nov 2026). De opslaan-knop als laatste in een kaart staat rechtsonder. Alle knoppen zijn `bo-btn` (de vijf `btn btn-primary` op Betalingen, Kassa, Producten en BTCPay zijn omgezet). CSS in `static/css/backoffice/settings-overzicht.css`, alleen onder `.settings-page`.

### Medewerkers (COMMIT_20)
Per medewerker één zichtbare knop (Rol wijzigen); Uitnodiging of wachtwoord-link opnieuw sturen, Pincode of 2FA resetten en Deactiveren (onderaan, rood) zitten achter "..." (`<details class="st-meer">`, werkt zonder JavaScript; uiterlijk van het actiemenu). De bevestigingsvragen bij deactiveren en 2FA resetten werken ongewijzigd. De kop van de tab is een `card-title`. Niet gedaan: de overige inline `style=`-attributen in de instellingen-templates (vooral kleurstalen op Uitstraling) zijn blijven staan.

## Menu's en paginakop

### Subpagina's als tabs
Subpagina's van een onderdeel staan als tabs onder de paginakop; acties (een pdf, een export, een nieuwe bestelling) blijven knoppen rechts in de kop (productowner, 29 nov 2026). Per onderdeel staan de tabs in `core/navigatie.py` `SUBNAV` (label, pagina, rolniveau, optioneel badge en module); een template zet `{% load navigatie_tags %}{% subnav "bestellingen" %}` onder de kop. Bij minder dan twee zichtbare tabs rendert er niets. Stijl: `.tab-bar` + `.tab.is-active` met modifier `.subnav` (`static/css/components/_tabs.css`, op telefoon horizontaal scrollen). Tests: `core/tests_navigatie_subnav.py`.

Toegepast op:
- **Bestellingen** (COMMIT_8): Overzicht, Herhalingen (rol >= 20), Mislukte pogingen (rol >= 20), Pin niet bevestigd (eigenaar, met badge). "+ Nieuwe bestelling" blijft een knop rechts in de kop. Geen kruimelpad op deze pagina's. Templates: `templates/orders/order_list.html`, `mislukte_pogingen.html`, `pin_niet_bevestigd.html`, `templates/recurring_orders/overview.html`.

- **Leveringen** (COMMIT_9): Wachtrij, Alle leveringen, Massabalans en Trace (die twee alleen met de bio-module `organic_admin_enabled`). Koppen in `.page-title`; de knop "Pakbon controleren" op het overzicht is weg (dat is nu de tab Wachtrij). Templates: `templates/sourcing/pakbon_wachtrij.html`, `pakbon_leveringen.html`, `massabalans.html`, `trace.html`.
- **Productie** (COMMIT_9): geen subpagina's; Productielijst en Bereidingsoverzicht zijn pdf-downloads en dus knoppen in de kop (`bo-btn-secondary`), geen gouden tekstlinks. Het kruimelpad "Dashboard / Productie" is weg.

- **Rapportage** (COMMIT_10): Overzicht, Integriteit, Uitbetalingen, Boekhouding-controle, Zonder boeking (alle vijf alleen voor de eigenaar, net als de pagina's). "Exporteer" blijft een knop in de kop. Rapportage staat in de zijbalk nu ook alleen voor de eigenaar (voorheen zag een medewerker de link en kreeg dan een weigering). Templates: `templates/orders/reports.html`, `reports_integrity.html`, `boekhouding_controle.html`, `zonder_boeking.html`, `templates/payments/uitbetalingen.html`.

Het tablabel staat in een eigen `<span>` (`templates/components/subnav_tabs.html`): djLint breekt de regel anders af en dan komt er witruimte in de link.

### Kruimelpad (COMMIT_11)
Alleen op dieper liggende pagina's (een bestelling, een recept, een klant samenvoegen, een productformulier), nooit op hoofdpagina's: daar zegt de zijbalk al waar je bent (productowner, 29 nov 2026). Altijd `<span class="sep" aria-hidden="true">›</span>` als scheiding en `aria-label="{% translate "Kruimelpad" %}"`; geen "Dashboard" meer vooraan (dat staat niet in het menu). Bewaakt door `core/tests_kruimelpad.py` (hoofdpagina's zonder kruimelpad, en een scan over alle templates op `breadcrumb-sep`, `/` en `orders:dashboard`).

### Eén tabstijl (COMMIT_12)
`.tab-bar`, `.tab-bar-tabs`, `.tab`, `.tab.is-active` en `.tab-count` staan alleen nog in `static/css/components/_tabs.css` (UI-letter 14px, actief = accentkleur, vet, onderstreept). De kopieën in `main.css`, `backoffice/orders-list.css` (schreefletter) en `backoffice/customer-detail.css` zijn weg. Actief is overal `.is-active` (orderdetail gebruikte `.active`). Het klantprofiel houdt zijn plakkende balk via de modifier `.tab-bar--sticky`.

### Eén periodeknop (COMMIT_13)
`.date-filter` (of `.date-filter-strip`), `.date-filter-btn` en `.date-filter-range` staan alleen in `static/css/components/_segment.css` (38px hoog, 500 13px UI-letter, actief = knopkleur), globaal geladen in `templates/base.html`. De kopieën in `backoffice/customer-detail.css`, `backoffice/production.css` en `backoffice/orders-list.css` zijn weg; alleen de mobiele schikking per pagina (`.orders-toolbar`, `.pm-filter-bar`) blijft daar. De keuzechips op Levering invoeren (`.lv-chip`) zijn geen pil meer maar volgen de radius-schaal.

### Eén actiemenu (COMMIT_14)
Alle "..."-menu's zien er hetzelfde uit: paneel en knop volgen `.action-menu` en `.kebab-btn` uit `main.css`. `static/css/components/_action_menu.css` geeft de vier andere menu's (`.orders-row-menu`, `.inv-row-menu`, `.order-detail-dropdown__menu`, `.mb-export-menu`) en knoppen (`.orders-kebab`, `.inv-kebab`) dat uiterlijk; hun eigen bestanden houden alleen positie en open/dicht-gedrag, zodat templates en JavaScript ongewijzigd blijven.

### Meldingenbel (COMMIT_15)
De stijl van de meldingenbel stond als inline `<style>` in `templates/base.html` met een harde rode kleur; hij staat nu in `static/css/components/_alert_bell.css` met tokens (`--color-error`), en de twee inline `style=` in de bel zijn classes (`.alert-bell-item-knop`, `.alert-bell-item-acties`). Daarmee is er in de bovenbalk ruimte voor de zoekbalk.

## Zoekbalk bovenin

### Zoekservice en endpoint (COMMIT_21)
`GET /zoeken/?q=...` (`core:globaal_zoeken`, `core/views_zoeken.py`, Django-view met `GlobaalZoekenForm`, alleen ingelogd, minimaal kassa-rol) geeft gegroepeerde treffers als JSON. Het werk zit in `core/services/globaal_zoeken.py` `zoek(tenant, tekst, staff_level=..., superuser=...)`:
- Bestellingen (rol >= 10): de zoekregel van de bestellijst (`filter_op_zoekterm`, alle periodes, e-mail, telefoon); exact bestelnummer bovenaan.
- Klanten (>= 20): naam, e-mail, bedrijf, telefoon (schrijfwijze-ongevoelig).
- Producten (>= 30): naam en artikelcode, niet gearchiveerd.
- Instellingen (eigenaar): de index van het instellingen-overzicht (`core/settings_index.py`).
- Pagina's: de zijbalk (`core/navigatie.py`) en de subpagina's (`SUBNAV`), met rol- en modulefilter.
Onder twee tekens: niets. Hooguit vijf per groep, hooguit zes queries. Tests: `core/tests_services_globaal_zoeken.py` (ook: andere bakkerij niet vindbaar, kassa-rol ziet geen klantgegevens).

### De zoekbalk (COMMIT_22)
Bovenin elke backoffice-pagina, in de `.top-bar` naast de meldingenbel (productowner, 29 nov 2026: een gewone zoekbalk, geen ⌘K-venster): `templates/components/zoekbalk.html`, ingevoegd in `templates/base.html` voor ingelogde medewerkers. Alpine-component `globaleZoekbalk` in `static/js/globaal-zoeken.js`: vraagt na 250 ms stilte `/zoeken/` op, toont de groepen in een lijst onder het veld, pijltjes kiezen, Enter opent, Esc maakt leeg of sluit, "/" zet de cursor in de zoekbalk (niet vanuit een ander invoerveld). Leeg veld toont recent gezocht (alleen in deze browser; zonder opslag gewoon niets). Alle teksten komen uit data-attributen, resultaten via `x-text` (nooit als HTML). Op telefoon een eigen rij over de volle breedte. CSS `static/css/components/_zoekbalk.css`. Tests: `tests-browser/unit/globaal-zoeken.spec.js`.

Het Alpine-component heet bewust niet `globaalZoeken`: taaltests zoeken op het Nederlandse woord "Zoeken" in anderstalige pagina's.
