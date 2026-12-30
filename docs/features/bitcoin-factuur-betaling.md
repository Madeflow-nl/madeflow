# Bitcoin betalen op een factuur

> Status: LIVE op productie. v2.64.1 (30 jul 2026) bracht de feature live;
> v2.65.0 (15 aug 2026) voegde de checkout-herkenbaarheid en vier
> alsnog-betalen-fixes toe. Beide betaalknoppen zijn na de deploy op de echte
> pagina bevestigd (iDEAL 30 jul, bitcoin 1 aug 2026).

Naast de webshop-checkout kan een klant nu ook een **factuur** met bitcoin
betalen. Dat gebeurt niet via een directe bitcoin-link, maar via een eigen
betaalpagina per factuur op het shop-domein van de bakker: daar kiest de klant
tussen iDEAL (Mollie) en bitcoin.

De machinekamer is dezelfde als bij webshop-orders: eigen BTCPay-store per
tenant, webhook met HMAC, server-side herverificatie, reconciliatie-cron. Zie
[bitcoin-betaalmethode.md](bitcoin-betaalmethode.md) voor die basis.

## Waarom een tussenpagina en geen directe bitcoin-link

Een BTCPay-invoice pint de koers en vervalt na ongeveer 15 minuten. Een link in
een factuurmail wordt soms pas op dag 12 aangeklikt; die zou dan naar een
verlopen invoice wijzen. Daarom is de link in mail en PDF **stabiel** (hij
verwijst naar de betaalpagina) en ontstaat de BTCPay-invoice pas op het moment
dat de klant op "Betaal met Bitcoin" klikt.

Als bijvangst dekt diezelfde pagina ook de iDEAL-route, die tot nu toe alleen in
de mail stond en niet op de PDF.

## De betaalpagina

`/betaal/f/<pay_token>/` op de shop-host van de tenant
(`shop/views/invoice_pay.py`).

- `Invoice.pay_token` is een onraadbaar 32-hex token (128-bit), gezet bij het
  aanmaken van de factuur. Zelfde principe als de PDF-bestandsnaam: de pagina is
  zonder login bereikbaar, dus het token is de enige horde.
- De URL staat altijd op de **shop-host** (`build_invoice_pay_url`), ook bij een
  tenant zonder eigen domein: dan `<slug>.madeflow.nl` via
  `Tenant.get_shop_domain()`. Niet op `settings.SITE_URL` terugvallen, want dat
  is per omgeving de backoffice-host en daar bestaat deze route niet. Dat gaf op
  de feature-server een 404 op de knop in de mail (26 jul 2026).
- De lookup gaat **altijd** samen met de tenant van de host. Een token van
  bakker A bestaat niet op de host van bakker B.
- **Beide** knoppen posten hierheen; het Form accepteert alleen een methode die
  op dat moment echt openstaat. Beperkt tot 10 pogingen per minuut per IP.
- De pagina werkt zonder JavaScript, staat in de huisstijl van de bakker, en
  toont bij de bitcoin-knop de "Wat is Bitcoin?"-uitleglink
  (`_bitcoin_uitleg_link.html`, gedeeld met de checkout).

**Beide knoppen posten naar de eigen view en sturen daarna door via een
tussenpagina.** Dat komt uit twee eisen die elkaar bijten.

De CSP stuurt `form-action 'self'` mee, en browsers passen die directive toe op
de hele redirect-keten na een formulier-submit. Een server-redirect naar Mollie
of de BTCPay-node wordt daardoor STIL geweigerd: de klant ziet een pagina die
niets doet (gebeurde op productie, 26 jul 2026). Het externe stuk gaat dus via
`templates/webshop/payment_redirect.html` (gedeeld met de "opnieuw
betalen"-knop van de webshop): een meta-refresh plus een zichtbare link, allebei
buiten `form-action`.

En de vraag "mag dit nog?" hoort bij de **klik**, niet bij het laden van de
pagina. De Mollie-knop was eerst een gewone `<a href>` met de betaallink erin
gebakken, precies om die CSP-val te ontlopen. Dat oordeel veroudert stil: een
tabblad dat sinds gisteren openstaat, of een pagina uit de browsercache, blijft
de knop tonen ook nadat de factuur met bitcoin is betaald. De klant betaalde dan
twee keer en de bakker moest met de hand terugstorten. Sinds de POST bepaalt
`_available_methods()` de keuze opnieuw uit de verse factuur, dus een betaalde
factuur toont het "deze factuur is betaald"-blok in plaats van een betaalroute.

| Knop | Externe call bij de klik | Waarom een POST |
|---|---|---|
| iDEAL of kaart | nee, de betaallink staat al in de database | Alleen om bij de klik te herchecken of de factuur nog openstaat. |
| Bitcoin | ja, de BTCPay-invoice ontstaat pas nu | Dezelfde hercheck, plus de bestemming is vooraf onbekend (de koers vervalt na ~15 min). |

Guardrail-test: `InvoicePayHercheckBijKlikTests` pint dat de Mollie-URL niet in
de pagina zelf staat en dat een inmiddels betaalde factuur niet meer doorstuurt.

Drie dingen kwamen mee met die POST-knoppen, alle drie omdat een formulier
andere eisen stelt dan een link:

- **De pagina mag niet uit de cache.** Hij draagt nu een CSRF-token en toont een
  betaalstatus, dus een herleefde kopie post met een verlopen token en laat een
  betaalde factuur onbetaald lijken. `Cache-Control: no-store`, zelfde maatregel
  als de order-statuspagina.
- **Een verlopen token mag de klant niet kwijtraken.** Django ververst het
  CSRF-geheim zodra iemand in- of uitlogt op de webshop, en juist het tabblad
  dat al een dag openstaat loopt daar tegenaan. De branded CSRF-pagina
  (`webshop/403_csrf.html`) leidt daarom terug naar de pagina waar de klant
  vandaan kwam in plaats van naar de homepage; die factuur-URL vindt hij anders
  alleen terug via zijn mail.
- **De rem van bitcoin mag iDEAL niet opeten.** De 10-per-minuut hoorde bij de
  BTCPay-tak; nu ook de gratis Mollie-tak post, staat de pagina-rem op 30/m en
  heeft bitcoin een eigen 10/m binnen de view. Die laatste blokkeert niet met
  een 403 maar met een leesbare melding op de eigen pagina. De webshop heeft
  daarnaast eindelijk een eigen 403 (`webshop/403.html`, `handler403` in
  `shop/urls.py`); daarvoor kreeg een geblokkeerde klant het kale
  "403 Forbidden" van Django, want `templates/403.html` bestaat niet.

De CSP verruimen was geen optie: elke bakker heeft zijn eigen BTCPay-host, dus
dat zou een per-tenant policy vragen met dezelfde stille faalmodus. Een
guardrail-test (`InvoicePayNoExternalRedirectTests`) blokkeert een toekomstige
server-redirect naar een externe host; Django's testclient volgt redirects
zonder CSP en ziet dit probleem dus nooit vanzelf.

Welke knoppen er staan:

| Situatie | Wat de klant ziet |
|---|---|
| Mollie-betaallink aanwezig, bitcoin-gate open | Beide knoppen |
| `?methode=ideal` of `?methode=bitcoin` (QR op de PDF) en die methode open | Alleen die knop, plus "Andere betaalwijze kiezen" als er meer is |
| Alleen Mollie-link | Alleen "Betaal met iDEAL of kaart" |
| Alleen bitcoin (geen Mollie-link) | Alleen "Betaal met Bitcoin" |
| Geen van beide | Uitleg: maak het bedrag over volgens de factuur |
| Factuur al betaald | Bevestiging "Deze factuur is betaald", geen knoppen |
| Creditnota of onbekend token | 404 |

De bitcoin-knop hangt aan de bestaande drievoudige poort (vlag + complete
koppeling + gezonde node, `bitcoin_gate_open`). Ligt de node plat, dan verdwijnt
alleen die knop; de klant ziet nooit een kale foutpagina.

## Flow van betaling tot betaald

1. **Mail of PDF** wijst naar de betaalpagina (zie hieronder).
2. **Klik op "Betaal met Bitcoin"**: `BtcpayService.create_invoice_for_invoice`
   maakt een verse EUR-invoice op de eigen store, met het factuurnummer als
   metadata, en legt een `Payment(invoice=..., method="bitcoin")` vast. Het
   record ontstaat pas na een geslaagde call; faalt de node, dan blijft er geen
   half record achter en krijgt de klant een nette melding.
3. **Klant betaalt** op de BTCPay-checkoutpagina en komt daarna terug op de
   betaalpagina.
4. **Webhook** `/api/payments/btcpay-webhook/` (HMAC over de raw body) roept
   `process_btcpay_invoice` aan, die de invoice altijd server-side herverifieert
   en daarna vertakt op het doel van de Payment: een order settelt zoals altijd,
   een factuur gaat naar `confirm_invoice_paid_from_bitcoin`.
5. **Factuur op betaald**: one-way (`is_paid`/`paid_at`), idempotent, en de
   boekhoud-betaling wordt gevlagd voor het bestaande achtergrond-command.
6. **Gemiste webhook**: de bestaande cron `reconcile_btcpay_invoices` pakt oude
   pending bitcoin-betalingen op via hetzelfde settle-pad, ook die van facturen.

## Waar de klant de link tegenkomt

- **Mail**: bij een bakker met bitcoin wijst de knop "Betaal direct" in de
  factuurmail en de herinnering naar de betaalpagina; bij alle andere bakkers
  gaat hij rechtstreeks naar Mollie, precies zoals voorheen.
- **Factuur-PDF** (sectie "Betalen", nov 2026): op een open factuur een kaart per
  route die echt open staat: overmaken (IBAN, kenmerk), iDEAL | Wero en
  Bitcoin/Lightning. Elke online kaart heeft een eigen QR met logo
  (foutcorrectie H) naar de betaalpagina met `?methode=ideal` of
  `?methode=bitcoin`; die pagina toont dan alleen die knop, met een link
  "Andere betaalwijze kiezen". Geen lange URL meer op papier. Geen enkele route
  betekent geen sectie. De balk betaalwijze/status staat alleen nog op een
  betaalde factuur. Het logo iDEAL | Wero is het overgangsmerk en gaat later naar
  alleen Wero.
- **Mollie-betaallink**: wordt direct na het aanmaken van de factuur gemaakt
  (`_plan_betaallink` in `invoice_service.py`, na de commit, niet voor een al
  betaalde factuur), niet pas bij het mailen. Zo heeft ook een factuur die de
  bakker zelf doorstuurt (klant zonder e-mail) een iDEAL-kaart.
- **Backoffice**: op de factuurdetailpagina staat bij een openstaande factuur de
  knop "Betaallink kopiëren", voor als de klant de mail kwijt is.

De gate-check in mail en PDF kijkt bewust alleen naar de vlag en de koppeling in
de database (`bitcoin_configured`), niet naar de gezondheid van de node. Twee
redenen: de mail-worker en de PDF-cron mogen geen externe calls doen, en een
platte node maakt de link niet dood (de pagina laat dan gewoon de bitcoin-knop
weg).

## Randgevallen

- **Meerdere pogingen**: elke klik maakt een nieuwe BTCPay-invoice, dus er
  kunnen meerdere pending Payments op één factuur staan. De eerste die settelt
  wint; de rest verloopt vanzelf. Op een al betaalde factuur maakt de pagina
  geen nieuwe invoice meer (voordeur én service).
- **Late betaling op een al betaalde factuur**: het geld is binnen, dus de
  Payment wordt wel op paid gezet, maar de factuur wordt niet opnieuw gemuteerd.
  Dit levert een luide errorlog `invoice_paid_after_already_paid` op; de bakker
  moet dan terugbetalen of de handmatige afvinking corrigeren.
- **Te laat of deels betaald** (`PaidLate`, `PaidPartial`): geen automatische
  settle, wel een errorlog. Menselijke blik nodig.
- **Creditnota's en EUR 0**: geen betaalpagina en geen BTCPay-invoice.
- **Refunds**: net als bij webshop-orders handmatig; er is geen bitcoin-refund
  in het platform.
- **De settle-lock is bewust `select_for_update(of=("self",))`** (alleen de
  Payment-rij). Payment heeft twee nullable doel-FK's (order en factuur);
  `select_related` maakt daar LEFT OUTER JOINs van en PostgreSQL weigert een
  kale `FOR UPDATE` op de nullable kant van een outer join. Zonder `of=("self",)`
  faalt élke settle op productie, terwijl de testsuite groen blijft omdat SQLite
  locking negeert. Niet terugdraaien.

## Boekhouding

Bij een Mollie-betaling registreert de koppeling de betaling in Moneybird met het
Mollie-transactie-id als kenmerk, waarmee Moneybird hem koppelt aan de uitbetaling
op de bank. Bij bitcoin is er geen bankuitbetaling om tegen af te letteren, dus zou
de debiteur openblijven. Daarom wordt een bitcoin-betaling direct geboekt, met het
BTCPay-invoice-id als kenmerk en een instelbare tegenrekening.

Die tegenrekening kiest de bakker in Instellingen > Boekhouding > Bitcoin-betalingen,
uit de rekeningen van de eigen Moneybird-administratie (nooit een vrij in te tikken
nummer). Is de rekeningenlijst nog niet opgehaald (bestaande koppelingen van voor
deze feature), dan toont de kaart een lege staat met de knop "Rekeningen ophalen";
daarna is er een ververs-knop (`orders/views/accounting_settings_api.py`). Drie
situaties:

| Keuze | Wat er gebeurt |
|---|---|
| Privé-rekening | De klant betaalde rechtstreeks naar de privé-wallet; de tegenboeking landt op Privé en de factuur sluit. |
| Zakelijke bitcoin-rekening (bv. Strike) | De betaling wordt op die rekening geboekt en de factuur sluit. Een latere EUR-uitbetaling naar de bank lettert de boekhouder af tegen diezelfde rekening. |
| Geen keuze | Alleen het kenmerk. De factuur sluit niet vanzelf; de boekhouder wijst de rekening later toe. Dit is geen bug. |

Een wijziging werkt alleen vooruit, nooit met terugwerkende kracht, en wordt gelogd
in het activiteitenlogboek. Fail-closed vangnet: een rekening-id dat niet (meer) in
de lijst van de koppeling voorkomt wordt genegeerd, zodat een opgeheven rekening
nooit een boeking op de verkeerde plek veroorzaakt.

**Verificatiestatus.** Dit is gebouwd op de publieke Moneybird API-documentatie, niet
op een live testcall. Bevestigd: het payment-object kent `financial_account_id` en
`GET financial_accounts.json` levert de actieve rekeningen. Niet bevestigd en daarom
bewust niet gebruikt: `manual_payment_action` (de docs noemen het veld, niet de
toegestane waarden). De praktijkcheck volgt bij de eerste echte bitcoin-betaling op
de feature-server.

De BTC-vermogenskant (koers, waardering, wat de bakker met de bitcoin doet)
blijft buiten platform-scope, zoals afgesproken in
[bitcoin-betaalmethode.md](bitcoin-betaalmethode.md).

## Code-wegwijzer

| Onderdeel | Waar |
|---|---|
| Token + koppeling Payment aan factuur | `orders/models/invoice.py`, `payments/models.py` |
| Token genereren en backfillen | `orders/services/invoice_pay_token.py` |
| Tenant van een Payment | `payments/payment_target.py` |
| BTCPay-invoice voor een factuur | `payments/services_btcpay.py` |
| Factuur op betaald zetten | `orders/services/invoice_payment_confirm.py` |
| Betaalpagina | `shop/views/invoice_pay.py`, `templates/webshop/invoice_pay.html`, `templates/webshop/payment_redirect.html` (gedeelde doorstuurpagina) |
| URL van de betaalpagina | `orders/services/invoice_pay_page.py` |
| Poorten | `pricing/services.py` (`bitcoin_gate_open`, `bitcoin_configured`) |
| Boekhoud-vertakking | `orders/services/accounting_payment_sync.py` |
| Rekeningenlijst ophalen | `orders/services/providers/moneybird.py` (`fetch_financial_accounts`) |
| Tegenrekening kiezen | `core/views_settings_boekhouding.py`, `templates/settings/_tab_boekhouding.html`, `orders/views/accounting_settings_api.py`, `static/js/settings-accounting.js` |
| PDF-sectie Betalen en QR | `orders/pdf/pay_section.py`, `orders/pdf/qr.py` (`qr_png_bytes_met_logo`), logo's in `static/img/payment/` |
