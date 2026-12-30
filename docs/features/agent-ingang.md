# Agent-ingang (MCP)

Status: live op prod sinds 21 nov 2026 (plan `docs/plans/PLAN_AGENT_INGANG_MCP.md`, ADR-0018).

Naamgeving: in schermen, mails en docs heet de client "AI-assistent" (niet "hulpje", besluit
De productowner 21 nov 2026).

## Wat het doet

Een eigenaar geeft een AI-assistent (Claude Code, Codex, een script) een eigen sleutel. Met die
sleutel kan de AI-assistent bestellingen van de eigen bakkerij lezen en kleine wijzigingen voorstellen.
Een wijziging gaat pas door als de mens hem in de client bevestigt. Mail, geld, status, annuleren
en verwijderen kunnen nooit via deze ingang.

## Waarom het bestaat

Zonder deze ingang moest een AI-assistent door de backoffice klikken in de browser (breekbaar, met alle
rechten van de ingelogde eigenaar) of een shell op de server gebruiken (onbeperkt). Beide zijn
ruimer dan nodig. Aanleiding: 19 nov 2026, één broodzak bij een bestelling zetten.

## Dreigingsmodel

| # | Dreiging | Maatregel |
|---|---|---|
| D1 | Sleutel gestolen (laptop, log, vault, git) | Alleen in de systeem-keyring; hash-only opgeslagen; prefix `mfa_`; verloop max 90 dagen; direct intrekbaar; smalle scopes |
| D2 | Prompt-injectie via klanttekst | Klanttekst apart als `klanttekst` (onbetrouwbaar, ingekort); schrijven alleen via voorstel en bevestigd uitvoeren; geen mail-, geld- of statustools |
| D3 | Tenant-lek | Tenant uit de host; sleuteltenant moet exact gelijk zijn; tenant-scoped querysets |
| D4 | Te ruime rechten | Gesloten scopelijst; overrulen is een aparte scope, alleen door een owner uit te geven |
| D5 | Ongemerkt misbruik | Oproeplog per aanroep; audit per wijziging met `actor_type=api`, maker en label |
| D6 | Brute force of overbelasting | IP-throttle vóór de sleutelcontrole; throttle per sleutel; uniforme 401 |
| D7 | Race en verouderde voorstellen | Voorstel eenmalig, 10 minuten, gebonden aan een versiehash; hercontrole onder lock |
| D8 | Bijwerkingen naar klant of geld | Geen mail, geen statusovergang; bestaande service-locks blijven gelden |
| D9 | Noodgeval | `AGENT_API_ENABLED` en tenantvlag `agent_api_actief`, beide standaard uit; uit is 404 |
| D10 | CSRF of browsermisbruik | Alleen de `Authorization: Agent`-header, geen sessie-auth op agent-routes |
| D11 | Maker verliest zijn rol | Bij elke aanroep moet de maker nog actieve owner zijn; anders 401 |
| D12 | Gekaapte sessie maakt een sleutel | Verse 2FA-code bij aanmaken; melding aan alle owners bij aanmaken en intrekken |

## Datamodel

- `api.AgentToken`: tenant, maker (`uitgegeven_door`, owner; zonder maker werkt de sleutel niet),
  label (uniek per tenant zolang actief), `token_hash` (SHA-256, nooit het geheim), `prefix`
  (alleen om te herkennen), `scopes` (lijst uit `AgentScope`), `verloopt_op` (verplicht, hooguit 90
  dagen), `revoked_at`, `last_used_at`, `last_used_ip`. `clean()` bewaakt rechten en verloop.
- `core.Tenant.agent_api_actief`: de tenantvlag, standaard uit.

## Scopes

- `bestellingen.lezen`: bestellingen zoeken en lezen, producten zoeken.
- `bestellingen.regels`: een regel toevoegen of een aantal wijzigen, in twee stappen.
- `capaciteit.overrulen`: een capaciteitstekort overrulen, alleen met een reden; vereist ook
  `bestellingen.regels`.
- `inkoop.lezen` en `inkoop.schrijven`: alleen op een aparte inkoopsleutel (ADR-0019 Regel 8). Het
  model en het formulier weigeren een combinatie met `beheer` of een bestellingen-scope, schrijven
  zonder lezen, en een looptijd boven 30 dagen (`MAX_LOOPTIJD_INKOOP`). Op de kaart voorkomt het
  formulier die weigering al (`_agent_sleutel_form.html`, Alpine `kiesInkoop()`): een vinkje bij
  inkoop zet de bestellings- en beheerrechten uit en vast, en de looptijd op 30 dagen (60 en 90 uit);
  "Inkoop invoeren" vinkt "Inkoop bekijken" mee aan.
- `boekingsdag.dichtzetten`: de websitesleutel (workshopbon op korenschoof.example, 14 dec 2026). Staat
  alleen: model en formulier weigeren elke combinatie (`BOEKINGSDAG_APART`), de kaart zet de andere
  vinkjes uit (Alpine `kiesWebsite()`). Hoort bij precies één boekingsproduct van de eigen tenant
  (`AgentToken.boekingsproduct`, verplicht, keuze op de kaart). Geen dagelijkse code, hooguit 90
  dagen, schrijfrem 30/u en hooguit 3 dichtzettingen per kalenderdag.

## Tools

Live (scope `bestellingen.lezen`, service `api/services/agent_lezen.py`):

| Tool | Route | Wat |
|---|---|---|
| `bestellingen_zoeken` | `GET /api/v1/agent/bestellingen/?tekst=&van=&tot=` | Hooguit 20 bestellingen op nummer of naam; datum = afhaal- of bezorgdatum; venster max 62 dagen; tekst of datum verplicht. 1 query. |
| `bestelling_lezen` | `GET /api/v1/agent/bestellingen/<nummer>/` | Kop, regels (id, product, naam, aantal, stukprijs, totaal) en `klanttekst` (opmerking en adres, elk max 500 tekens). 3 queries, los van het aantal regels. Onbekend of andere tenant: 404. |
| `producten_zoeken` | `GET /api/v1/agent/producten/?tekst=&bestelnummer=` | Hooguit 20 bestelbare producten met prijs in de prijsgroep van de klant (zelfde filter als de productkiezer). |

De output is een expliciete allowlist; telefoon en e-mail gaan nooit mee. `klanttekst` is vrije
tekst van klanten: een AI-assistent moet die als onbetrouwbaar behandelen (D2).

### Schrijven in twee stappen (scope `bestellingen.regels`)

Service `orders/services/agent_wijziging.py`, model `api.AgentVoorstel`:

- `maak_voorstel` wijzigt niets aan de bestelling. Het legt vast wat de AI-assistent wil (een product
  erbij, of het aantal van één regel), controleert of de bestelling nog bewerkbaar is (geen
  factuur, `can_edit_lines`, geen gesplitste hoofdbestelling) en geeft een capaciteitsoordeel
  (`past` of `tekort` met de bakkerszin, inclusief pot en kilo's). Een product moet te koop zijn
  in de prijsgroep van de klant, net als in de productkiezer. Aantal 1 tot en met 99; geen
  aantal 0, geen verwijderen, geen prijs.
- `voer_uit` werkt eenmalig, binnen 10 minuten, alleen met dezelfde sleutel, en alleen als de
  versie van de bestelling (status, factuur, regels) gelijk is aan die bij het voorstel; alles
  onder lock. Daarna dezelfde `OrderEditService` als de backoffice, met `actor_type=api` en de
  maker van de sleutel als uitvoerder, plus een activiteitenregel `agent_wijziging` met het
  sleutellabel. Nooit mail, nooit status. Een capaciteitstekort weigert (zonder overrulen); het
  voorstel blijft dan ongebruikt. De toeslag kleine bestelling wordt niet herrekend, net als in de
  backoffice.
- Bij aantal wijzigen gaat de volledige regelset mee naar `update_order_lines`, met de huidige
  stukprijs incl. btw, zodat er geen regel verdwijnt.

| Tool (madeflow-mcp) | Route | Wat |
|---|---|---|
| `regel_voorstel` | `POST /api/v1/agent/voorstellen/` met `bestelnummer`, `product_id`, `aantal` | Voorstel, 201 met `voorstel_id`, `capaciteit`, `klant_krijgt_mail: false`. |
| `aantal_voorstel` | `POST /api/v1/agent/voorstellen/` met `bestelnummer`, `regel_id`, `aantal` | Idem voor een aantal. |
| `voorstel_uitvoeren` | `POST /api/v1/agent/voorstellen/<id>/uitvoeren/` | 200 uitgevoerd; 404 onbekend, 403 andere sleutel, 409 al gebruikt, bestelling gewijzigd of capaciteitstekort, 410 verlopen, 400 niet bewerkbaar. |

**Capaciteit overrulen** (scope `capaciteit.overrulen`, besluit 1a): alleen met `overrulen=true`
en een `reden` van minstens 10 tekens in het voorstel (serializer en service). De scope wordt bij
uitvoeren opnieuw gecontroleerd. Uitvoeren geeft dan `force` door aan dezelfde service als de
backoffice.

**Logs-tab:** elke uitvoering schrijft naast de regel-events een AuditLog-marker
`agent_wijziging` (`orders/services/audit.py`, `log_agent_wijziging`) met sleutellabel, overrulen
en reden; de Logs-tab toont "Via agent <label>", bij overrulen met "(capaciteit overschreden:
<reden>)".

Rem: 30 schrijfacties per uur per sleutel. De toolbeschrijving van `voorstel_uitvoeren` zegt dat
hij alleen na expliciete goedkeuring van de gebruiker mag; in Claude Code komt hij nooit op een
allowlist, zodat elke uitvoering een permissievraag geeft.

## Brede sleutel

Plan `docs/plans/PLAN_AGENT_BREDE_SLEUTEL.md`, ADR-0019 (status Geaccepteerd). Een scope `beheer`
voor alles behalve de rode lijst, alleen na een dagelijkse TOTP-ontgrendeling; direct schrijven met
"Zet terug", twee stappen voor mail, prijs, status, annuleren en publiceren; een klanttekst-rem van
30 minuten; een logboek met hashketen, nachtelijk anker en controle; de app op een databaserol
zonder superuser. Het runbook volgt per commit.

### Scope beheer en dagelijkse ontgrendeling (ADR-0019 Regel 3)

`AgentScope.BEHEER` ("Alles behalve de rode lijst"). `HeeftAgentScope` laat een view met
`agent_scope = BEHEER` alleen door als de sleutel een lopende `AgentOntgrendeling` heeft; anders
403 "Sleutel op slot". Ontgrendelen: `POST /api/v1/agent/ontgrendel/` met `{"code": "123456"}`
(MCP-tool `ontgrendel(code)`), service `api/services/agent_ontgrendel.py`. De code wordt
gecontroleerd tegen het bevestigde TOTP-device van de maker (`verify_login_code`, met replay- en
misserbescherming), geldt tot de eerstvolgende 04:00 lokale tijd en hooguit 20 uur, en hoort bij
één sleutel. Rem: 5 pogingen per minuut per sleutel, bovenop de schrijfrem. Na `MAX_MISLUKT` (3)
foute codes in 24 uur gaat de sleutel op pauze met het alarm `ontgrendel_mislukt`, en een volgende
poging gaat niet meer langs het device: elke foute code verhoogt namelijk de login-throttle van de
eigenaar, en zo houdt iemand met alleen de sleutel hem niet uit zijn eigen login. Elke poging is een
logboekregel (zonder de code); een ontgrendeling vanaf een adres dat deze sleutel nog niet kende,
geeft het alarm `nieuw_ip`. Een gepauzeerde of ingetrokken sleutel komt niet eens door de
authenticatie (401). Tests: `api/tests/test_services_agent_ontgrendel.py`.

### Rode lijst (ADR-0019 Regel 2)

`api/services/rode_lijst.py`: rode apps (accounts, auth, OTP, payments, platform_admin,
integrations, sessies), rode modellen (`core.Tenant`, `core.TenantStaff`, alle agent-sleutel- en
logboekmodellen) en rode modules die een agent-view nooit mag importeren. Uitbreiden mag;
inkrimpen alleen met een nieuwe ADR. Tests: `api/tests/test_services_rode_lijst.py`.

### agent_actie en klanttekst-rem (ADR-0019 Regels 4 en 5)

Elke brede schrijfactie loopt door `api/services/agent_actie.py`. Een domein registreert per tool
een `Handler(domein, kleur, bereid)`; `bereid(tenant, params)` wijzigt niets en geeft een
`Voorbereid` terug: object (`app_label.Model`), `voor`, `na`, een zin in bakkerstaal en een
`uitvoer`-functie die de bestaande domeinservice aanroept. `voer_uit` eist een lopende
ontgrendeling (anders 403), weigert een rood object (`api/services/rode_lijst.py`; logregel
`rode_lijst` plus alarm), en voert groen direct uit (atomair; bij een fout een logregel `fout`).
Oranje-plus en alles binnen de klanttekst-rem wordt een `AgentBeheerVoorstel`: eenmalig, 10 minuten,
zelfde sleutel, en geweigerd (409) als de toestand `voor` intussen veranderde. De rem gaat aan
zodra een sleutel in zijn ontgrendeling klanttekst krijgt (`markeer_klanttekst`) en duurt 30
minuten. Meer dan 30 geslaagde wijzigingen per uur per sleutel geeft het alarm
`veel_wijzigingen`. Tests: `api/tests/test_services_agent_actie.py`.

### Routes van scope beheer

Drie routes, elk in `tests/auth_entrypoints.json` (`api/views/agent_beheer.py`):
`POST beheer/lees/` en `POST beheer/actie/` met `{"tool": ..., "params": {...}}`, en
`POST beheer/voorstellen/<id>/uitvoeren/`. De tools staan in een gesloten register: elk domein in
`api/agent_domeinen/` registreert zijn lees- en schrijftools (`agent_lezen_beheer.registreer`,
`agent_actie.registreer`) en valideert zijn `params` zelf met een serializer. Een actie geeft 200
(uitgevoerd) of 202 (voorstel). Leest een tool klanttekst (`Lezer.bevat_klanttekst`), of leest een
sleutel een bestelling met een opmerking of adres, dan gaat de klanttekst-rem aan. Zit de sleutel
dan op slot, dan onthoudt `agent_ontgrendel.onthoud_klanttekst` het lezen 30 minuten (cache), en een
ontgrendeling in dat venster begint met de rem aan. MCP-client:
`beheer_uitvoeren(voorstel_id)` (nooit op een allowlist). Guard: `tests/test_agent_rode_lijst.py`
faalt als een agent-view of -domein een rode module importeert, of als een schrijvende
beheer-route niet door `agent_actie` loopt. Tests: `api/tests/test_agent_beheer.py`.
De bestaande leesroute `bestellingen/<nummer>/` zet de rem ook aan (`api/views/agent.py`).

### Logboekscherm en Zet terug (ADR-0019, besluit 2a)

"Bekijk wat de AI-assistenten deden" (`?agent_log=1` op de owner-tab Koppelingen) toont bovenaan
de wijzigingen uit het logboek (`api/services/agent_terugzetten.py`, template
`settings/_agent_logboek.html`): per dag, per regel een zin in bakkerstaal, uitkomst, sleutel en
domein, en hooguit 3 gewijzigde velden (de rest achter "en N meer"). De ketenstatus staat erboven:
groen "Logboek ongeschonden t/m <laatste anker>", of rood "Logboek beschadigd" met "Vrijgeven"
als er sleutels op pauze staan. Daaronder het oproeplog zoals voorheen. Anker- en controleregels
worden niet getoond. "Zet terug" bestaat alleen voor tools waarvan de handler `terug` heeft; hij
herstelt via dezelfde handler, maar weigert met het verschil als het object na de agent-actie al
door iemand anders is gewijzigd. Terugzetten en vrijgeven zijn nieuwe logboekregels met de eigenaar
als maker, plus een activiteitenregel. Na zo'n POST landt de eigenaar weer op het logboek. De
sleutelkaart toont bij een beheersleutel "Ontgrendeld tot", "Op slot" of "Op pauze na alarm".
Querybudget logboek: 1 telling, 1 pagina, 1 voor teruggezette regels. Tests:
`api/tests/test_services_agent_terugzetten.py`, `api/tests/test_agent_logboek_scherm.py`.
Render-check 22 nov 2026 lokaal (test-HTML met huisstijltokens) op 1100 en 375 px: zoals de
mockup, geen horizontale scroll.

### Domein recepten (COMMIT_8)

`api/agent_domeinen/recepten.py`. Lezen: `recepten_zoeken` (hooguit 20 op naam) en `recept_lezen`
(productiegegevens met het batchgewicht `batch_g`, per actief gekoppeld product het gewicht,
ingrediënten met gram en procent, stappen, allergenen en ingrediënten zonder allergeneninfo).
Schrijven, groen en terug te zetten: `recept_productie_wijzigen` (batchgrootte, batchgewicht
`batch_g` in gram, productie- en bakverlies, via `sla_recept_op` zoals het scherm (R13c; een verlies
`null` = volgt de standaard, ook bij "zet terug")) en `recept_stappen_wijzigen` (volledige lijst, via
`save_preparation_steps`).
Agent-contract sinds R16d (8 dec 2026): `batch_g` (1 g tot 1.000.000 g, 0,01 g) gaat via `pas_toe`
`ZetBatch` (G5: alle regels naar rato; per batch volgt het stuk, V-batch), na een meegestuurd
aantal. Het stuksgewicht hoort bij het product: `final_weight` en het oude `batch_gewicht` (vóór
5 dec 2026 een andere betekenis) geven 400 met een melding en schrijven niets; een logboekregel met
een van die velden kan niet worden teruggezet (nooit als batch gelezen). Een deeg dat niet eenduidig
is (tot R7c) weigert een batchgewicht. De MCP-beschrijving (`tools/madeflow_mcp`) is de bron voor de
agent.
Bewust nog niet: ingrediënten en grammen, want `update_recipe` vervangt alles tegelijk (bloembasis,
voordegen, batch-invoer); dat krijgt een eigen commit met allergenen voor en na. MCP-tools met
dezelfde namen. Tests: `api/tests/test_agent_domein_recepten.py`.

### Domein producten en voorraad (COMMIT_9)

`api/agent_domeinen/producten.py`. Lezen: `producten_beheer_zoeken` (hooguit 20, met voorraad en de
getoonde prijs per prijsgroep). Schrijven: `voorraad_zetten` (groen, via `zet_voorraad_stand`; een
verschil omlaag telt als derving; terugzetten alleen als het product al voorraad hield) en
`prijs_wijzigen` (oranje-plus: altijd een voorstel, via `set_product_price`, in de conventie van de
prijsgroep, incl. of excl. btw). Bewust nog niet: naam, omschrijving, foto en bestelbaar, want die
lopen nu via het productformulier zonder losse service. Tests:
`api/tests/test_agent_domein_producten.py`.

### Domein planning (COMMIT_11)

`api/agent_domeinen/planning.py`. Lezen: `deegpotten_lezen`. Schrijven, groen en exact terug te
zetten (ook terug naar "geen afwijking"): `daglimiet_zetten` (daglimiet van een product voor één
afhaaldag, via `set_daily_capacity_override`; leeg = vaste limiet, 0 = uitverkocht) en
`deegpot_kilos_zetten` (kilo's van een deegpot voor één bakdag, via `set_day_kilos`; leeg =
weekschema). Bewust nog niet: agenda, tijdsblokken en dichtdagen (geen losse service). Tests:
`api/tests/test_agent_domein_planning.py`.

### Websitesleutel: boekingsdagen (workshopbon, 14 dec 2026)

Service `api/services/agent_boekingsdag.py`, views `api/views/agent_boekingsdag.py`, scope
`boekingsdag.dichtzetten`. Voor een eigen website die een boeking (workshop) buiten de webshop
verkoopt; webshop en website mogen een dag nooit allebei verkopen.

| Route | Wat |
|---|---|
| `GET boekingsdagen/?product_id=&van=&tot=` | Per dag waarop het product te koop is: `bezet` of `vrij`. Bezet = één niet-geannuleerde bestelling (`get_ordered_quantity`), of de cap-motor noemt de dag vol (daglimiet 0). Venster max 400 dagen, max 60 dagen per vraag. Alleen datums. |
| `POST boekingsdagen/dicht/` `{product_id, datum, reden}` | Altijd onder `_lock_capacity_row` (capacity-root of pot, dezelfde rij als de muur van `create_order`, zonder het snelpad van `check_and_reserve`): staat er een bestelling of zegt de cap-motor nee, dan 409 zonder wijziging; anders daglimiet 0 via `set_daily_capacity_override` (200). Eén boeking per dag geldt dus ook zonder of met een hogere daglimiet (koude blik H1). Alleen het product van de sleutel (anders 404), alleen toekomst (max 400 dagen) op een verkoopdag (400), het 4e dichtzetten op een kalenderdag 429 (geteld onder dezelfde grendel, dus ook bij een burst). `reden` 3-80 tekens zonder `@`. Activiteit `agent_boekingsdag_dicht`, logboekregel (domein `boekingsdag`, ook bij een weigering) en een mail aan de eigenaren per dichtzetting (`emails/agent_boekingsdag_dicht.html`). Openzetten kan alleen in de backoffice of met `daglimiet_zetten`. |

Nakijken (besluit manager 14 dec 2026, "geen dubbele boekingen"): de webshop-checkout houdt de
grendel alleen tijdens de toets, niet tot de bestelling is weggeschreven
(`order_create._validate_capacity`, buiten de order-transactie). Daarom telt `dichtzetten` de
bestellingen binnen de grendel, wacht `NAKIJKEN_SECONDEN` (2 s) en telt opnieuw. Kwam er een
bestelling bij, dan 409 met `"reden": "webshop_tegelijk"`: de website boekt niet en meldt het,
de daglimiet blijft 0 (de dag is door die bestelling toch vol). Dit gebeurt in MadeFlow omdat de
websitesleutel bewust geen bestellingen kan lezen.

Bekend punt (koude blik M1, zo gelaten): de nacontrole is een pauze, geen grendel. Schrijft de
webshop zijn bestelling pas later dan 2 s na de toets weg (trage database, lock-wacht), dan ziet
de nacontrole hem niet. Het venster is in de praktijk milliseconden en heeft dezelfde wortel als
het venster tussen twee webshopklanten onderling. De structurele fix (toets en wegschrijven in één
transactie, grendel tot de commit) staat in de wachtrij van de manager.
Tests: `api/tests/test_agent_boekingsdag.py`.

### Domein bestelstatus (COMMIT_13)

`api/agent_domeinen/bestelstatus.py`: `status_zetten` (oranje-plus, altijd een voorstel) via
`OrderStatusService.transition` met `via="agent"`, dus dezelfde overgangen en sloten als de
backoffice. Toegestaan: processing, ready_pickup, ready_shipping, completed, cancelled; nooit
refunded, failed of pending. Standaard geen klantmail (`notify_customer=False`); met
`klant_mailen` wel, plus het alarm `mail_klant`. Annuleren van een betaalde bestelling start geen
terugbetaling; het voorstel zegt dat. Geen "Zet terug". Tests:
`api/tests/test_agent_domein_bestelstatus.py`.

### Domein klantmail (COMMIT_14, besluit 11)

`api/agent_domeinen/klantmail.py`: `klant_mailen(bestelnummer, onderwerp, tekst)`, oranje-plus en
dus altijd eerst een voorstel met de volledige tekst. Precies één ontvanger: de klant van die
bestelling; de AI-assistent typt nooit zelf een adres en het adres komt niet in het logboek. Een
mailadres in de tekst wordt geweigerd (de privacycheck van het logboek draait nu vóór elke
uitvoering). Hooguit 10 per dag; na verzenden het alarm `mail_klant`. Template
`emails/agent_klantmail.html` (alinea's, dan de groet uit `AgentInstelling.mail_groet`, leeg =
"Groet," en de bakkerijnaam). Nog niet: de vaste Korenschoof-onderkant met tak-foto; die vraagt een
afbeelding per bakkerij als instelling. Tests: `api/tests/test_agent_domein_klantmail.py`.

### Pagina's: één schrijver (COMMIT_12a, besluit 10)

Het bijwerken van een pagina staat niet meer in `pages/views_settings.py` maar in
`pages/services_bijwerken.py` (`werk_pagina_bij`, `huidige_velden`): systeempagina houdt slug en
dynamische inhoud, "assortiment" blijft actief, slug uniek per tenant, inhoud door `sanitize_html`,
activiteitenregel `page_updated`. Het scherm en de agent gebruiken dezelfde functie. Tests:
`pages/tests_services_bijwerken.py`.

### Instellingen op de sleutelkaart

Op de kaart Agent-toegang (alleen eigenaar, ingang aan) staan twee velden: "Controlegetal en
alarmen naar" (`AgentInstelling.anker_ontvanger`) en de groet onder een klantmail
(`mail_groet`). Service `api/services/agent_instelling.py` (`lees`, `zet`): alleen een actieve
eigenaar; logboekregel zonder het adres; activiteitenregel. Het adresveld is een
`StrictEmailField` (`core/email_fields.py`), zoals elk e-mailveld aan de voordeur. Querybudget kaart: 4. Tests:
`api/tests/test_services_agent_instelling.py`.

Tenant-poort (`tests/test_tenant_scoping.py`): de zes logboek- en ontgrendelmodellen tellen mee
(`EXPECTED_TENANT_MODEL_COUNT`). Drie queries zijn bewust gemarkeerd `# tenant-unscoped`: de
ontgrendeling op `token_id` (`agent_actie.markeer_klanttekst`, `agent_ontgrendel.actieve`; de
sleutel hangt aan één tenant) en `agent_anker.betrokken_tenants` (nachtcron, alleen tenant-id's).

### Domein website-inhoud (COMMIT_12b)

`api/agent_domeinen/inhoud.py`. Lezen: `paginas_lezen` (lijst, of één pagina met `pagina_id`) en
`faq_lezen`. Schrijven, oranje-plus (de tekst staat direct live, dus altijd een voorstel) en terug
te zetten: `pagina_wijzigen` (titel, tekst, omschrijving; via `werk_pagina_bij`; tekst van een
systeempagina geweigerd) en `faq_wijzigen` (vraag, antwoord, zichtbaar; via `FaqItemSerializer`,
dezelfde schrijver als het scherm). Niet: aanmaken, verwijderen, herordenen, blokken op pagina's,
de tab Teksten. Tests: `api/tests/test_agent_domein_inhoud.py`.

### Logboek (ADR-0019 Regel 6)

`api.AgentLogboek` legt elke actie via een brede sleutel vast: volgnummer, tijd, sleutel (id en
label), maker, ontgrendel-id, IP-hash, tool, domein, object, `voor` en `na`, uitkomst, voorstel-id,
`terugzetting_van`, `vorige_hash` en `hash`. Bewust zonder foreign keys naar sleutel of maker
(een `SET NULL` zou een `UPDATE` zijn); de tenant staat op `PROTECT`. Ruwe IP-adressen staan apart
in `AgentLogboekIP` (na 180 dagen te wissen); het logboek houdt alleen een HMAC van het IP.

- **Alleen toevoegen**: de app-rol heeft op `api_agentlogboek` alleen `SELECT, INSERT`
  (`ALLEEN_TOEVOEGEN_TABELLEN`); een rij-trigger weigert `UPDATE` en `DELETE`, ook voor de
  eigenaar. Geen TRUNCATE-trigger: die zou de testrunner blokkeren, en de app-rol mist het recht.
- **Hashketen**: `api/services/agent_logboek.py`, `schrijf` onder `pg_advisory_xact_lock` per
  tenant; `hash = sha256(vorige_hash + canonieke JSON)` over vaste velden (`KETEN_VELDEN`, nieuwe
  velden alleen achteraan). `controleer_keten` geeft het eerste kapotte volgnummer.
- **Privacy**: `schrijf` weigert velden als e-mail, telefoon, wachtwoord, token, IBAN en TOTP, en
  waarden die op een mailadres lijken.
- **Tests**: `api/tests/test_services_agent_logboek.py` (keten, privacy, tenant, en op PostgreSQL:
  trigger, rechten van de app-rol, een eigenaar die de trigger omzeilt, parallel schrijven).

### Anker en nachtelijke controle (ADR-0019 Regel 6, lagen 3 en 4)

`api/services/agent_anker.py`. Om 00:00 maakt `agent_logboek_anker` per betrokken tenant (ingang
aan of regels in het logboek) een anker: eerst een logboekregel `anker`, dan een rij in
`AgentLogboekAnker` (alleen toevoegen, eigen trigger) met datum, volgnummer en hash. Het
controlegetal verlaat de server in de platform-digest van 00:05 (`send_mail_digest`, blok
"Logboek AI-assistenten" via `ankers_voor_digest`, naar `PLATFORM_DIGEST_EMAIL`); een betrokken
tenant zonder anker van vandaag staat daar rood. Is `AgentInstelling.anker_ontvanger` ingevuld,
dan gaat daar altijd ook een losse mail heen, ook als het hetzelfde adres is: een eigen installatie
draait geen digest, en ook op MadeFlow kan de digest een nacht falen. Idempotent per dag;
ook een dag zonder acties krijgt een anker. Het anker zit vanzelf in de versleutelde offsite-dump
(`scripts/backup_db.sh` dumpt de hele database). Om 04:00 rekent `agent_logboek_controleer` de keten
na en vergelijkt elk anker met de regel op zijn volgnummer, zodat ook een consistent herschreven
keten opvalt. Bij een breuk: alle sleutels van die tenant op pauze, een alarm `keten_breuk`, en
exit 1. "Vrijgeven" (`agent_terugzetten.geef_vrij`) schrijft de breuk die er dan is als
`erkende_breuk` in zijn logboekregel; is de eerste breuk de volgende nacht nog die erkende, dan
rekent `controleer` alleen verder vanaf de vrijgeef-regel (`eerste_breuk(tenant, vanaf,
vorige_hash)`). Een nieuwe breuk daarna geeft opnieuw alarm en pauze. Tests:
`api/tests/test_services_agent_anker.py`.

### Alarm en pauze (ADR-0019, besluit 7)

`api/services/agent_alarm.py`: `alarm(tenant, soort, details)` schrijft een logboekregel en mailt
met onderwerp `[MadeFlow-alarm] ...` naar `AgentInstelling.anker_ontvanger` (één rij per tenant, bewust niet op `Tenant`), of, als die leeg
is, naar alle actieve eigenaren. Soorten: `keten_breuk`, `rode_lijst`, `nieuw_ip`,
`veel_wijzigingen`, `mail_klant`. `AgentToken.gepauzeerd_op` zet een sleutel stil
(`is_bruikbaar` geeft dan `False`) tot een eigenaar vrijgeeft. Tests:
`api/tests/test_services_agent_alarm.py`.

### Runbook: databaserol (ADR-0019 Regel 7)

De app (web, celery, cron) verbindt met `DATABASE_URL`; migraties, `createcachetable` en het
inrichten van de rollen draaien in `entrypoint.migrate.sh` met `DATABASE_URL_EIGENAAR`. Op prod en
feature is dat een eenmalige service `migrate` in `docker-compose.prod.yml`; web, worker en cron
(niet cron) starten pas als die geslaagd is (`service_completed_successfully`). Faalt een migratie,
dan faalt de deploy luid en blijven web en de workers op "Created" staan tot de volgende geslaagde
deploy; cron en dus de backup lopen door. Staging en de eigen installatie
hebben die service niet; daar roept `entrypoint.prod.sh` het script zelf aan (`MIGRATIE_IN_WEB`). Na elke migratie
draait `db_rol_inrichten` (idempotent): rol aanmaken of herstellen (LOGIN, geen superuser, geen
CREATEDB/CREATEROLE, geen CREATE in `public`), rechten op alle tabellen en sequences, default
privileges voor nieuwe tabellen, en alleen `SELECT, INSERT` op de tabellen in
`core/services/db_rol.py:ALLEEN_TOEVOEGEN_TABELLEN`. Bij elke start meldt `db_rol_controleer` het
als de app toch als superuser verbindt.

Backup-rol: staat `DATABASE_URL_BACKUP` in de env, dan richt `db_rol_inrichten` ook een rol in met
alleen leesrecht (`backup_rol_inrichten`: LOGIN, geen superuser, lid van `pg_read_all_data`, dus ook
nieuwe tabellen). `scripts/backup_db.sh` dumpt met `DATABASE_URL_BACKUP`. Alleen waar cron
`POSTGRES_PASSWORD` nog heeft (staging, eigen installatie, oude compose) valt hij terug op
`POSTGRES_USER`; op prod en feature is dat wachtwoord in cron leeg, dus daar is de URL verplicht. Tests: `core/tests_services_db_rol.py` (`BackupRolTests`),
`tests/test_backup_pipeline.py`.

Geen eigenaarswachtwoord in app-containers: `docker-compose.prod.yml` geeft web, worker,
mail-worker en cron `POSTGRES_USER`, `POSTGRES_PASSWORD` en `DATABASE_URL_EIGENAAR` leeg mee
(`environment` wint van `env_file`), en web en de workers ook `DATABASE_URL_BACKUP`. Zo hebben ook
processen die docker zelf start (healthcheck, `compose exec`) ze niet; een gekaapte app kan ze dus
niet uit `/proc/<pid>/environ` halen. Alleen `migrate` en `db` kennen de eigenaar. De entrypoints
wissen dezelfde variabelen daarnaast nog zelf (voor staging en oude compose-files).
`settings/deploy.py` keurt `POSTGRES_PASSWORD` alleen als het niet leeg is. Cron houdt alleen de
backup-URL (alleen lezen); zonder die URL faalt de backup luid. Tests:
`tests/test_db_rol_entrypoints.py` (ook de compose-file), `tests/test_cron_env_whitelist.py`,
`tests/test_backup_pipeline.py`.

Uitrol per omgeving (productowner, via SOPS en deploy). Let op de volgorde bij de backup-rol: eerst
`DATABASE_URL_BACKUP` in de env (oude code negeert hem), dan pas de code met de `migrate`-service
deployen; die zet het eigenaarswachtwoord in cron leeg, dus zonder backup-URL faalt de backup.
1. Kies een wachtwoord voor de app-rol (bv. `openssl rand -hex 24`).
2. In de env: `DATABASE_URL_EIGENAAR` = de huidige `DATABASE_URL`; `DATABASE_URL` =
   `postgres://madeflow_app:<wachtwoord>@db:5432/<POSTGRES_DB>`.
3. In de env: `DATABASE_URL_BACKUP` = `postgres://madeflow_backup:<ander wachtwoord>@db:5432/<POSTGRES_DB>`.
   Stap 1 t/m 3 in één keer, zonder dat een wachtwoord op het scherm komt:
   `scripts/db_rol_env_app.sh . secrets/<omgeving>.env.sops` en daarna
   `scripts/db_rol_env_backup.sh . secrets/<omgeving>.env.sops`. Beide stoppen zonder wijziging als
   de waarde er al staat. Daarna de secrets-file committen zoals bij `make secret-edit-*`.
4. Deploy. In de log van `migrate` (`docker logs <project>-migrate-1`): "App-rol madeflow_app
   ingericht" en "Backup-rol madeflow_backup ingericht"; in de log van `web`: "geen superuser. Goed.".
5. Controle: `docker compose exec web python manage.py db_rol_controleer --streng` geeft exit 0, en
   de eerstvolgende backup in `/app/logs/backup.log` zegt "OK: backup created". Migraties opnieuw
   draaien: gewoon opnieuw deployen (`make deploy-test` / `make deploy-prod`); `migrate` draait bij
   elke `up`. Web kan het niet meer, en een kale `docker compose run` mist de ontsleutelde env.

Terugvalweg: `DATABASE_URL` terug op de oude waarde en `DATABASE_URL_EIGENAAR` leeg, deploy.
`DATABASE_URL_BACKUP` blijft staan: de backup-rol staat los van de app-rol, en zonder die URL faalt
de backup op prod en feature. De rol
blijft bestaan en kan geen kwaad. Geen codewijziging nodig.

Grens: dit houdt de app tegen (en een gekaapte app of een AI-assistent), niet iemand met root op
de server; die kan alsnog superuser worden.

## Inkoopsleutel (op de branch, nog niet op prod)

Plan `docs/plans/PLAN_AGENT_INKOOP.md`, ADR-0019 Regel 8. Een aparte sleutel met alleen
`inkoop.lezen` en `inkoop.schrijven` laat de geplande inkooptaak op de Mac onbewaakt pakbonnen
aanbieden, regels koppelen en leveringen bevestigen. Die sleutel heeft geen TOTP, geen voorstel en
geen "Zet terug". In plaats daarvan weigert de server een bevestiging met 409 bij een van vier
grenzen: niet rond, een regel boven 400 kg, een gekoppelde regel met een onbekend gewicht, of meer
dan 1% afwijking van het verwachte netto. Alleen een owner geeft de sleutel
uit, voor hooguit 30 dagen. De sleutel gaat niet samen met `beheer` of een bestellingen-scope. Er
geldt een rem van 200 schrijfacties per uur, en elke schrijfactie komt in het logboek. Views met
`agent_scope = inkoop.schrijven` krijgen `AgentInkoopSchrijfThrottle` (200 per uur per sleutel,
`schrijfrem` in `api/views/agent_base.py`) in plaats van de 30 per uur. Elke schrijfactie schrijft
met `api/services/agent_inkoop_log.py` `log_inkoop` een logboekregel in domein `inkoop`, met de
levering als object.

Leestools (scope `inkoop.lezen`, `api/views/agent_inkoop.py` op `api/services/agent_inkoop_lezen.py`;
output-allowlist zonder bestand, bestands-URL of prijzen; `ruwe_naam` en leverancier zijn tekst van
de bon en dus onbetrouwbaar, V-I5):

| Tool | Route | Wat | Queries |
|---|---|---|---|
| `leveringen_zoeken` | `GET inkoop/leveringen/?leverancier=&van=&tot=&status=` | hooguit 50, nieuwste eerst, met aantal regels | 1 |
| `levering_lezen` | `GET inkoop/leveringen/<id>/` | kop + regels (hoeveelheid, eenheid, inhoud, netto, ingredient, soort, controle) | 2 |
| `ingredienten_zoeken` | `GET inkoop/ingredienten/?tekst=` | hooguit 50 actieve ingrediënten | 1 |

Schrijftools (scope `inkoop.schrijven`, rem 200 per uur; `api/services/agent_inkoop_schrijven.py`
op de services van `sourcing`; elke actie, ook een weigering, een logboekregel met alleen id en
status, en een activiteitenregel "via agent <label>"):

| Tool | Route | Wat |
|---|---|---|
| `bon_aanbieden` | `POST inkoop/bonnen/` (multipart `foto`) | alleen PDF, 25 MB, inhoud gecontroleerd; 201 met concept-levering (`bied_bon_aan`) |
| `levering_herlezen` | `POST inkoop/leveringen/<id>/herlezen/` | niet-bevestigde levering met bestand opnieuw lezen; anders 409 |
| `levering_annuleren` | `POST inkoop/leveringen/<id>/annuleren/` | alleen een concept; anders 409 |
| `regel_koppelen` | `POST inkoop/leveringen/<id>/regels/<regel>/koppelen/` | alleen een concept; actief ingrediënt, inhoud en stuks per colli; de server rekent het netto (`set_regel_inhoud` + `regel_klopt`) en geeft het terug; biolabel en prijs blijven staan |
| `levering_handmatig` | `POST inkoop/handmatig/` | 1-50 regels, altijd een concept met `geen_prijzen`; alleen een bestaande leverancier op naam, anders 400 |
| `levering_bevestigen` | `POST inkoop/leveringen/<id>/bevestigen/` (`verwacht`: per regel `regel_id` en `netto_g`) | alleen een concept, via `bevestig_levering` zonder `toch`; 409 met alle `redenen` |

Grenzen per tool. `levering_bevestigen` toetst grens 1-3 (`bevestig_levering`, dezelfde als het
reviewscherm) en grens 4, die alleen voor de agent geldt: elke gekoppelde productregel moet een
verwacht netto hebben dat hooguit 1% afwijkt van het gewicht dat de massabalans telt. Een
regel-id dat niet bij de levering hoort, telt ook als weigering. Een `toch`-veld geeft 400. Bij
een weigering noemt het antwoord grens 1-3 en 4 samen: de 62.500 kg-regel van 18 nov 2026 geeft
dus zowel "meer dan 400 kg" als "meer dan 1% verschil". Een kloppend maar verzonnen netto boven
400 kg strandt op grens 2. `regel_koppelen`, `levering_herlezen` en `levering_annuleren` weigeren
een bevestigde levering met 409, zodat een bevestigde levering via de agent niet meer verandert.
`levering_handmatig` maakt een concept dat pas meetelt na `levering_bevestigen`. Het runbook
staat bij "Inkoop onbewaakt (runbook)".

## Grens (live in code)

- Routes onder `/api/v1/agent/` (`api/urls_agent.py`), alleen op de backoffice-host, elk
  geregistreerd in `tests/auth_entrypoints.json`. Eerste route: `GET /api/v1/agent/ping/`
  (bakkerij, sleutellabel, rechten; `Cache-Control: no-store`).
- Authenticatie: `api/authentication/agent_token.py`, header exact `Authorization: Agent <geheim>`;
  principal is de sleutel, geen user. Elke fout: dezelfde 401.
- `api/views/agent_base.py` (`AgentAPIView`): volgorde noodschakelaar (404), foutenrem (10 foute
  pogingen per minuut per IP, daarna 429, ook voor een goede sleutel), IP-rem (120/m),
  authenticatie, scope-permissie (`HeeftAgentScope`), rem per sleutel (lezen 60/m, schrijven 30/u).
  De tellers staan in de gedeelde cache (Redis op productie).
- `last_used_at` en `last_used_ip` worden hooguit eens per minuut bijgewerkt.

## Oproeplog en bewaartermijn

`api.AgentCallLog`: één regel per agent-aanroep met tenant, sleutel (leeg bij een foute sleutel),
tool, statuscode, duur, ids van geraakte objecten en IP. Nooit zoektermen, klanttekst of de
request-body. Geen regel bij een uitgeschakelde ingang (404) of een rem (429), zodat een aanval
geen schrijfstroom wordt. Bewaartermijn 180 dagen: `agent_oproeplog_opruimen` draait elke nacht om
03:40 (`scripts/crontab`, `deploy/zelf/crontab`). Dit is een privacy-afspraak: IP-adressen worden
niet langer bewaard. Hetzelfde command wist ook de ruwe adressen in `AgentLogboekIP` na 180 dagen;
het logboek zelf houdt alleen `ip_hash`, dus de keten blijft heel.

### Zichtbaar voor de eigenaar: "Wat deden de AI-assistenten" (21 nov 2026)

Instellingen > Koppelingen > "Bekijk wat de AI-assistenten deden" (`?agent_log=1` op dezelfde
owner-only tab). Per regel: tijd, sleutel ("Onbekende sleutel" bij een foute), actie in
bakkerstaal, uitkomst (Gelukt, Geweigerd, Sleutel geweigerd, Fout), duur, IP en de geraakte
bestellingen als link. Filters op sleutel, actie, uitkomst en datum; 50 per pagina, nieuwste
eerst. Op de kaart staat per sleutel het aantal aanroepen en weigeringen van de afgelopen 7 dagen
met een link naar zijn log.

- Service: `api/services/agent_oproeplog.py` (`lees_filters`, `pagina`, `samenvatting_per_sleutel`).
  De filters komen binnen via `AgentLogFilterForm` (`api/forms.py`); een ongeldig veld valt weg,
  de rest telt, nooit een fout. Voorstel-ids worden vertaald naar de
  bestelling; ids van een andere tenant worden nooit een link.
- Querybudget: 3 queries per pagina (4 met voorstellen); de kaart 3 in totaal.
- `bestellingen_zoeken` logt sinds deze versie de ids van de gevonden bestellingen (en geeft `id`
  mee in de kop, zoals `bestelling_lezen` al deed).
- Tests: `api/tests/test_services_agent_oproeplog.py`.

## Noodschakelaar

`AGENT_API_ENABLED` (env, standaard uit) en de tenantvlag `agent_api_actief` (standaard uit). Een
van beide uit betekent 404 op alle agent-routes.

## Runbook

### Hercontrole 2FA

Een sleutel aanmaken op de beheerkaart vraagt opnieuw de 2FA-code (besluit 4a). Generieke
voorziening: `accounts/services/hercontrole.py` (`bevestig`, `is_vers`, `vergeet`), route
`POST /account/hercontrole/` (bewust niet onder de TOTP-vrije prefix `/account/2fa/`), decorator
`vereist_verse_2fa` (403 met `hercontrole: true` zonder verse code). Geldig 5 minuten, gebonden
aan de gebruiker, weg na uitloggen. Zonder bevestigd TOTP-device lukt hij nooit. Brute force:
`verify_token` throttelt zelf en de route heeft een ratelimit van 5 per minuut per gebruiker.

### Sleutel aanmaken

Via de beheerkaart: Instellingen, Koppelingen, kaart "Agent-toegang (MCP)" (alleen owners; de
demo-tenant ziet hem niet). Schakelaar aan, "Sleutel aanmaken": naam, rechten (regels vereist
bekijken, overrulen vereist regels), looptijd 30/60/90 dagen en een verse 2FA-code. Het geheim
staat één weergave lang in de sessie en verschijnt in een geel blok met kopieerknop; daarna nooit
meer. Code: `api/views/agent_kaart.py`, `api/forms.py`, `templates/settings/_card_agent_toegang.html`
(+ `_agent_sleutel_rij.html`, `_agent_sleutel_form.html`), `static/css/backoffice/agent-toegang.css`.
Render-check 19 nov 2026 lokaal tegen de mockup (desktop): formulier, geheim-blok, lijst en
intrekvraag kloppen; een op de kaart gemaakte sleutel gaf 200 op ping en zoeken. 375px niet in de
browser gecontroleerd (venster liet zich niet verkleinen); de mobiele regels zijn die van de mockup.

Platform-noodpad (MadeFlow-beheer, op de server):

```
python manage.py agent_token_uitgeven --tenant <slug> --eigenaar <e-mail owner> \
    --label "Claude op laptop" --scope bestellingen.lezen [--scope ...] --dagen 90
```

Het geheim (`mfa_...`) verschijnt één keer op stdout. Alleen een actieve owner kan uitgeven
(`api/services/agent_token.py`, `geef_uit`). Alle owners krijgen een mail (label, rechten, wie,
wanneer, verloop; nooit het geheim).

### AI-assistent koppelen (madeflow-mcp)

De client staat in `tools/madeflow_mcp/` (eigen `pyproject.toml`, los van de Django-requirements;
afhankelijkheden `mcp` en `keyring`, beide MIT). Eenmalig per computer:

```
pipx install ./tools/madeflow_mcp            # of: pip install ./tools/madeflow_mcp
keyring set madeflow-mcp https://backoffice.<bakkerij>.nl    # plak de sleutel (mfa_...)
claude mcp add madeflow --env MADEFLOW_MCP_ADRES=https://backoffice.<bakkerij>.nl -- madeflow-mcp
```

Het adres mag ook in `~/.config/madeflow-mcp/config.toml` (`adres = "https://..."`). De sleutel
staat alleen in de systeem-keyring (op macOS de Keychain), nooit in een configbestand, mail,
chat of de vault. Zonder adres of sleutel start de server niet; alleen https, behalve
`http://localhost`/`127.0.0.1` voor een lokale ontwikkelserver. Foutmeldingen bevatten nooit de
sleutel.

**Regel:** zet een schrijftool (zoals `voorstel_uitvoeren`) nooit op een allowlist in de client.
Elke wijziging hoort een permissievraag te geven die de mens zelf bevestigt.

Tests: `cd tools/madeflow_mcp && python -m unittest discover -s tests` (geen netwerk, geen
Django; de servertests draaien alleen als `mcp` geïnstalleerd is, bijvoorbeeld met de
pipx-python). Lokaal bewezen 19 nov 2026: ping, zoeken, producten en een nette 404 tegen de
devserver.

### Inkoop onbewaakt (runbook)

ADR-0019 Regel 8. De inkooptaak draait zonder mens, met een eigen sleutel en een eigen profiel in
de client. De productowner installeert de launchd-taak zelf; dit runbook installeert niets.

1. **Sleutel.** Een owner maakt op de kaart Agent-toegang een sleutel met alleen
   `inkoop.lezen` en `inkoop.schrijven`, voor hooguit 30 dagen (de server weigert langer of een
   combinatie met andere rechten). Label bijvoorbeeld "Inkoop Mac".
2. **Keyring.** `keyring set madeflow-mcp-inkoop https://backoffice.<bakkerij>.nl` en plak het
   geheim. Dat is een andere dienst dan `madeflow-mcp`: de gewone sleutel en de inkoopsleutel
   raken elkaar nooit.
3. **Client.** Profiel en bonnenmap gaan via de omgeving:
   ```
   claude mcp add madeflow-inkoop \
     --env MADEFLOW_MCP_ADRES=https://backoffice.<bakkerij>.nl \
     --env MADEFLOW_MCP_PROFIEL=inkoop \
     --env MADEFLOW_MCP_BONNENMAP=<map met bon-PDF's> -- madeflow-mcp
   ```
   Met `MADEFLOW_MCP_PROFIEL=inkoop` registreert de server alleen de negen inkooptools.
   `bon_aanbieden` opent alleen een PDF binnen de bonnenmap, na het oplossen van symlinks en `..`,
   tot 25 MB. Zonder bonnenmap weigert hij elke bon. Een onbekend profiel of een ontbrekende
   sleutel laat de server niet starten (fail-closed).
4. **Permissies.** Een onbewaakte run kan geen vraag beantwoorden. Alleen in de projectmap van
   deze taak staan de inkooptools (`mcp__madeflow-inkoop__*`) vooraf in
   `.claude/settings.local.json`. Dit is de uitzondering op de regel hierboven, en ze geldt alleen
   voor dit profiel: de grenzen 1-4, de rem van 200 per uur en het logboek zitten in de server,
   niet in de instructie. De agent breidt die lijst nooit zelf uit.
5. **launchd.** Volgens het vault-patroon "onbewaakte Claude-agent op launchd": een expliciet
   `PATH`, een lockfile met PID-check, exit 2 zonder sleutel, en een melding via `osascript` op
   `RESULTAAT:`-regels. Voorbeeld met plaatshouders:
   ```xml
   <plist version="1.0"><dict>
     <key>Label</key><string>nl.<bakkerij>.inkoop</string>
     <key>ProgramArguments</key><array>
       <string>/bin/zsh</string><string><map van de taak>/inkoop.sh</string>
     </array>
     <key>StartCalendarInterval</key><dict><key>Hour</key><integer>7</integer></dict>
     <key>EnvironmentVariables</key><dict>
       <key>PATH</key><string>/opt/homebrew/bin:/usr/bin:/bin</string>
     </dict>
     <key>StandardErrorPath</key><string><map van de taak>/inkoop.err</string>
   </dict></plist>
   ```
   `inkoop.sh` draait in de projectmap `claude -p "/inkoop"`. De skill omzetten naar deze tools
   gebeurt buiten deze repo.
6. **Na een run.** Elke schrijfactie staat in het logboek op de kaart Agent-toegang, domein
   inkoop. Een geweigerde bevestiging blijft een concept in de wachtrij; de bakker kijkt ernaar
   en kan in het scherm met een reden toch bevestigen.

### Intrekken

Via de beheerkaart: "Intrekken" bij de sleutel, bevestigen in het venster. Platform-noodpad:

```
python manage.py agent_token_intrekken --tenant <slug> --sleutel-id <id> --bevestig
```

Intrekken werkt direct en is definitief; alle owners krijgen een mail. Een sleutel valt ook weg
zodra de maker geen actieve owner meer is (`vind` controleert dat bij elke aanroep).

### Noodschakelaar gebruiken

Gepland.

## Publicatieveiligheid

Synthetische testdata; geen echte bestelnummers of namen in code, tests of deze doc. Beide
schakelaars staan standaard uit. Het oproeplog bewaart geen vrije tekst en wordt na 180 dagen
opgeruimd.

## E2E-bewijs (feature-server, 19 nov 2026)

Testbakkerij `testbakker-feature`, account `claude-test` (owner), via de echte kaart en de echte
`madeflow-mcp`-client (script, geen geheimen in de uitvoer). Na deploy van `db90f1ff1`
(`AGENT_API_ENABLED=true` via `secrets/feature.env.sops`):

| Stap | Uitkomst |
|---|---|
| Inloggen met 2FA, kaart zichtbaar, agent-toegang aan | OK |
| Sleutel maken met verse 2FA-code; geheim één keer zichtbaar, daarna niet meer | OK |
| `ping`, `bestellingen_zoeken`, `bestelling_lezen` (klanttekst apart, geen e-mail) | OK |
| `regel_voorstel` broodzak: capaciteit `past`, bestelling ongewijzigd | OK |
| `voorstel_uitvoeren`: broodzak erbij; tweede keer geweigerd ("al uitgevoerd") | OK |
| Logs-tab van de bestelling: "Via agent <label>" | OK |
| Geen klantmail (EmailDeliveryLog: alleen `agent_token_melding` aan eigenaren) | OK |
| Intrekken op de kaart; daarna 401 | OK |
| Agent-toegang uit; daarna 404 | OK |
| `producten_zoeken` vond de broodzak niet | Klopt: niet te koop in prijsgroep Retail van deze klant |

Twee vondsten, beide gefixt op `feature-agent-voorwerk`:
- Cloudflare weigerde de standaard user-agent van Python-urllib (fout 1010, 403). De client stuurt
  nu `madeflow-mcp/0.1` (`930f47cef`).
- Een voorstel liet een product toe dat niet te koop is in de prijsgroep van de klant; nu
  geweigerd, net als in de productkiezer (`6be4081b9`).

Herhaling na deploy van `1a30f2116` (20 nov 2026), alle stappen hierboven opnieuw OK, plus:

| Stap | Uitkomst |
|---|---|
| `producten_zoeken` toont de broodzak (niet in prijsgroep Retail) niet | OK |
| `regel_voorstel` met de broodzak: "Dit product is niet bestelbaar voor deze klant." | OK |
| `regel_voorstel` + `voorstel_uitvoeren` met een product uit de prijsgroep (id 163) | OK |

Permissievraag in Claude Code (20 nov): `madeflow-mcp` via pipx, sleutel in de Keychain, server
`madeflow-test` in Claude Code. In een headless run met de lees- en voorsteltools toegestaan maakte
Claude een voorstel (id 3, past) en werd `voorstel_uitvoeren` door de harness geweigerd
(`permission_denials`); de bestelling bleef ongewijzigd. Let op: in de auto-modus van Claude Code
beslist een classifier en niet de mens; zet `voorstel_uitvoeren` daarom nooit in een allow-lijst. Restant op de testbakkerij: één
broodzakregel (19 nov) en één regel van een ander product (20 nov) op een testbestelling.
