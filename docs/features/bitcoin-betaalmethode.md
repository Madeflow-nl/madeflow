# Bitcoin als betaalmethode (BTCPay)

> Status: e2e geverifieerd op de feature-server (23 jul 2026, order
> KRS-2026-0103); zie de sectie "E2e-verificatie" onderaan.

Webshop-klanten kunnen met bitcoin afrekenen via de eigen BTCPay Server-store
van de bakker (non-custodial: eigen xpub per tenant, MadeFlow zit nergens
tussen het geld). De omzet blijft in euro; BTCPay legt de koers vast in de
invoice (raw response in `Payment.metadata`).

## Poorten (fail-closed)

De optie verschijnt in de checkout alleen als ALLE poorten open staan:

1. Feature gate `Tenant.bitcoin_enabled`: de eigenaar zet hem zelf aan in de geldstap van de boekhoudwizard (besluit 7, 30 nov 2026), of MadeFlow via de Django-admin. De dagelijkse digest meldt een bakkerij met bitcoin aan maar zonder gekoppelde wallet als "niet-gekoppeld", nooit als "betalen werkt" (keuze eigenaar 2 dec 2026).
2. Complete koppeling `TenantPaymentSettings.btcpay_configured` (server-URL,
   store-ID, API-key, webhook-secret; koppelkaart op Instellingen > Betalingen,
   key wordt live geverifieerd voor opslaan).
3. Gezonde node: `BtcpayService.health_ok()` (per tenant ~2 min gecachet;
   onbereikbaar of niet-gesynchroniseerd = optie verdwijnt).
4. "bitcoin" aangevinkt bij de prijscategorie (Instellingen > Bestelproces,
   checkbox alleen zichtbaar achter de feature gate).

De cascade (`get_effective_payment_methods`) filtert "bitcoin" weg zodra een
poort dicht is, ook als hij handmatig in `allowed_payment_methods` staat.

## Outbound URL-policy

`payments/outbound_url.py` en `payments/btcpay_transport.py` begrenzen al het
server-side verkeer naar de configureerbare BTCPay-host. Alleen HTTPS zonder
credentials is toegestaan. De policy valideert host en poort en controleert
ieder IPv4- en IPv6-adres uit de volledige DNS-antwoordset. Een onoplosbare
host, lege antwoordset, gemengde publieke en niet-publieke set of enige andere
twijfel wordt volledig afgekeurd. De gevalideerde verbinding wordt daarna aan
een van die publieke IP-adressen gepind, terwijl de oorspronkelijke hostnaam
voor TLS-certificaatcontrole en de Host-header behouden blijft. Zo kan DNS niet
tussen policycheck en socketverbinding naar een intern adres wisselen.

Requests gebruikt voor deze calls geen omgevingsproxy, automatische redirects
of automatische retries. Redirects worden maximaal drie keer en per hop door
dezelfde URL- en DNS-policy gestuurd. Ze moeten dezelfde origin houden, zodat
de API-key nooit naar een andere host gaat. Een POST wordt alleen bij 307 of 308
opnieuw verstuurd; een 301, 302 of 303 faalt dicht. De store-ID wordt bij het
formulier en opnieuw in de service beperkt tot 1 tot 100 ASCII-letters en
cijfers, zodat hij nooit een extra URL-padcomponent kan vormen. Netwerkverkeer
voor webhook-herverificatie gebeurt vóór de database-row-lock; alleen de lokale
statusmutatie valt binnen de transactie.
Het transport kan optioneel streamen voor header-only beveiligingsprobes; BTCPay-calls behouden
standaard hun volledige responsebody. Ook in streamingmodus blijven alle redirect- en IP-gates actief.

## Flow

1. Checkout: klant kiest "Betalen met Bitcoin" als gewone radio-rij (de rij
   zelf blijft zonder subtekst, keuze van de productowner 23 jul 2026: ruimte); de CTA wordt
   "Betalen met Bitcoin" via de bestaande `ctaLabel`-logica (die zet er alleen
   "Betaal met " voor als het label dat woord nog niet bevat), nul
   JS-wijzigingen. Onder de betaalknop verschijnt een vertrouwensregel
   ("Rechtstreeks aan de bakker", bitcoin-logo, "On-chain of via Lightning")
   plus een link "Wat is Bitcoin?" naar uitleg. Reden: Mollie had daar al een
   slotje met logo's en bij bitcoin bleef een kale knop over, juist bij de
   methode die klanten het minst kennen. Het logo is het officiele bitcoin-merk
   uit BTCPay (`static/img/payment/bitcoin.svg`), zodat de webshop hetzelfde
   toont als de BTCPay-pagina een klik later. Het blok staat in een partial en
   wordt op twee plekken ingeladen: de desktop-zijbalk en de mobiele
   betaalsheet. Dat laatste is geen detail: `_checkout.css` verbergt
   `.checkout-sidebar` onder 1441px, dus alleen in de zijbalk zetten betekent
   dat telefoons en tablets niets zien. Voor Lightning is er bewust geen
   logo: dat protocol heeft er geen (BTCPay serveert voor
   `bitcoin-lightning.svg` hetzelfde bestand als voor `bitcoin.svg`).
2. Plaatsen: `place_webshop_order` maakt een EUR-invoice op de eigen store
   (`BtcpayService.create_invoice`), Payment(pending, method="bitcoin") en
   redirect naar de BTCPay-checkoutpagina via het bestaande
   `checkout_url`-veld. Node-fout = `payment_error`-pad, order blijft pending.
   EUR 0-orders settelen via `settle_zero_amount_order`; demo-tenants via de
   demo-shortcut (geen invoice).
3. Webhook `/api/payments/btcpay-webhook/`: HMAC-SHA256 over de raw body
   (`BTCPay-Sig`, timing-safe, secret van de via de Payment geresolvede
   tenant), daarna ALTIJD server-side herverificatie (`get_invoice`).
   `InvoiceSettled` = Payment paid + order `pending -> processing` (zelfde
   transitie-side-effects als Mollie). Idempotent; altijd 200.
4. `Expired`/`Invalid` raken alleen de Payment; de order blijft pending zodat
   de klant via het bestaande retry-pad opnieuw kan betalen. `PaidLate`/
   `PaidPartial` = luide error-log, geen automatische settle (bakker beslist).

## Read-side en vangnet

- Dagomzet: bitcoin volgt het mollie-pad (besteldag, `REVENUE_STATUSES`) in
  `generate_daily_revenue`; de split krijgt een eigen "bitcoin"-sleutel. De
  BTC-vermogenskant blijft de eigen administratie van de bakker
  (buiten platform-scope).
- **Eigen debet-tegenrekening.** De dagomzet-boeking heeft een vierde
  systeemrol `bitcoin` naast 1300/1600/kas (`SYSTEM_LEDGER_KEYS`); de bakker
  kiest de rekening op Instellingen > Boekhouding. `_debet_account_for_method`
  (Moneybird én Exact) stuurt `method == "bitcoin"` daarheen en valt bewust
  **niet** terug op 1300: op die tussenrekening hoort een Mollie-uitbetaling
  tegenover te staan die op de bank binnenkomt, en die komt bij bitcoin nooit —
  elke bitcoin-order zou er een niet-afletterbaar bedrag achterlaten. Zonder
  gekozen rekening faalt de dagomzet-sync luid (fail-closed), zoals bij elke
  andere ontbrekende mapping.
  De rij is alleen zichtbaar bij `tenant.bitcoin_enabled` (geen dode dropdown);
  de sleutel zit wél altijd in de save-allowlist.
  LET OP — twee ID-ruimtes, niet uitwisselbaar: dit is een **ledger**-account
  (`ledger_accounts_mapping`, general journal document). Het factuur-spoor
  gebruikt een **financial**-account (`bitcoin_financial_account_id`, uit
  `financial_accounts`) als keuze, maar boekt de betaling op het **grootboek** dat
  Moneybird aan die wallet koppelt (`ledger_for_financial_account`): op de
  wallet-rekening zelf zette Moneybird hem op "Te rubriceren ontvangen betalingen"
  (Lotus, 29-09-2026). Lukt het opzoeken niet, dan de oude route (rekening). Zie
  `orders/services/accounting_payment_sync.py`.
- Order-detail: methode "Bitcoin" + regel "Betaald via Bitcoin"
  (aparte context-var `paid_btcpay_payment`, bewust los van `paid_payment`
  zodat de Mollie-refund-UI niet op een bitcoin-betaling verschijnt).
- Betaald-status elders: `Order.is_paid` en `packing_slip_payment_text`
  (`orders/models/order_payment_properties.py`) kennen "bitcoin" naast "mollie",
  dus de betaal-badge in de orderlijst (kassa-geschiedenis + backoffice, via
  `orders/views/order_list_api.py`) en de pakbon lezen "Betaald". Bitcoin is daar
  **Payment-leidend**: alleen een settled BTCPay-betaling telt, want anders dan bij
  Mollie blijft `payment_method` ook op "bitcoin" staan als de invoice verloopt
  (retry-pad). Dekking: `orders/tests_bitcoin_paid.py`.
- Kassabon: `_PAYMENT_LABELS` in `orders/services/receipt.py` heeft een eigen
  label "Bitcoin", zodat de bon "Betaald · Bitcoin" toont in plaats van de ruwe
  methodecode.
- Vangnet gemiste webhooks: management-command `reconcile_btcpay_invoices`
  (cron) loopt over pending bitcoin-payments ouder dan 30 min en settelt via
  HETZELFDE pad als de webhook (`process_btcpay_invoice`, geen tweede
  waarheid). Tenant zonder config of onbereikbare node = item overslaan met
  log, rest verwerkt gewoon.

## Refunds (v1 = handmatig)

Er is bewust geen refund-knop voor bitcoin. Terugbetalen doet de bakker zelf,
op een van deze manieren:

1. Vraag de klant om een bitcoin-adres of Lightning-invoice en stort terug
   vanuit de eigen wallet (BTCPay kan hierbij helpen via Refund op de
   invoice, dat genereert een claim-link voor de klant).
2. Of maak het gewoon in euro over (bank), zoals bij een contante teruggave.

Het orderbedrag blijft in euro geadministreerd; een koersverschil tussen
betaling en teruggave is voor rekening van de gekozen route. De
Mollie-refund-UI verschijnt bewust niet op bitcoin-orders.

## Wat doe je met de ontvangen bitcoin (drie routes, neutraal)

De keuze is aan de bakker; MadeFlow staat er buiten (non-custodial). De
dagomzet boekt in alle gevallen gewoon het euro-bedrag van de bestelling.

1. **Direct omzetten naar euro.** Verkoop de ontvangen BTC (bijv. via een
   exchange of BTCPay-payout) en boek de bankontvangst in Moneybird tegen de
   dagomzet. Vermogensrisico ~0; er kan een klein koersverschil ontstaan
   tussen settle en verkoop (boek dat als koersresultaat).
2. **Aanhouden op de zaak.** De BTC blijft bedrijfsvermogen. De dagomzet
   staat al in euro; de BTC-positie zelf is balansadministratie
   (waardering/herwaardering) die buiten MadeFlow om in de boekhouding loopt.
3. **Naar privé.** Onttrekking: boek het euro-bedrag als privé-opname in
   Moneybird; de BTC verhuist naar een privé-wallet.

Disclaimer: de boekhouder stelt de definitieve fiscale verwerking vast; dit
overzicht is een werkwijze-schets, geen belastingadvies.

## Infra-randvoorwaarden (per deelnemende tenant)

- Eigen BTCPay-store op de node met eigen xpub (non-custodial) en, optioneel,
  Lightning. Default currency EUR, speed policy 1 confirmatie (Lightning is
  direct).
- Zet je Lightning aan, dan MOET ook "Add hop hints for private channels to
  the Lightning invoice" aan (Store > Lightning > Settings). De node staat
  niet in de publieke Lightning-graph (Tor-only adres, prive kanaal), dus
  zonder hop hint bevat de bolt11 geen route en kan geen enkele wallet
  betalen: de klant ziet alleen "kan niet routeren". Deze optie staat PER
  STORE uit, dus elke nieuwe tenant heeft deze stap apart nodig. Gevonden op
  19 aug 2026 via een echte klantbestelling die strandde; achtergrond in de
  vault-note "hop-hints-moeten-aan-anders-is-lightning-dood".
- Publiek bereikbare BTCPay (Cloudflare Tunnel; zie memory
  `reference_startos_bitcoin_node`: cloudflared draait op het host-OS van de
  node, buiten het gebaande Start9-pad; na een StartOS-update checken).
- Store-scoped Greenfield API-key (alleen invoice create + view) en een
  webhook op de store naar `/api/payments/btcpay-webhook/` van de
  omgeving, met het secret dat ook op de koppelkaart staat.

## Node offline

Fail-closed op elke laag: de checkout-optie verdwijnt (health-cache, max ~2
min naijl), een submit die de node net mist krijgt het nette
`payment_error`-pad (order blijft pending), de webhook-verwerking weigert
zonder server-side herverificatie, en de reconciliatie-cron loopt gemiste
settles in zodra de node terug is. De rest van de shop merkt er niets van.

Omdat dit stille degradatie is, maakt dezelfde cron hem zichtbaar: per
tenant met gate + complete koppeling voedt hij de systeem-alert
`bitcoin_node_down` (de bel in de backoffice, niet wegklikbaar zolang de
node down is, sluit vanzelf bij herstel). Live doorlopen 23 jul 2026 met
het cloudflared-uit-scenario.

## Ontvangstruimte: waarschuwing voordat Lightning stilvalt

Een Lightning-kanaal kan maar zoveel ontvangen. Zit het vol, dan valt de
bitcoin-knop stil, en aan een toonbank merk je dat pas met een klant voor je
neus. Daarom een tweede alert naast `bitcoin_node_down`:
`bitcoin_inbound_low`, gevoed door dezelfde cron-sweep (elke 30 minuten,
`_sweep_node_state`).

- **Meting**: `BtcpayService.lightning_inbound_sats()` leest
  `/lightning/BTC/channels` en telt per actief kanaal `capacity - localBalance`
  op. Drie dingen die alleen uit een echte call bleken (21 aug 2026, BTCPay
  2.4.3): het pad gebruikt de **crypto-code `BTC`**, niet de payment-method-id
  `BTC-LN` (die geeft `unknown-cryptocode`); het veld heet **`isActive`**; en de
  bedragen staan in **millisatoshi**. Een `remoteBalance`-veld bestaat niet. De
  testdata in `payments/tests_btcpay_inbound.py` is letterlijk de respons van de
  echte node, juist omdat de eerste versie op een afgeleide aanname strandde.
- **Aparte sleutel.** Dat endpoint eist `btcpay.store.canuselightningnode`; de
  koppelsleutel heeft bewust alleen invoice-rechten en krijgt er een 403 (live
  geverifieerd). Daarom een tweede, optionele sleutel
  `TenantPaymentSettings.btcpay_lightning_api_key`, versleuteld opgeslagen,
  alleen door de cron gebruikt en nooit vanuit een webrequest. Hij telt niet mee
  in `btcpay_configured`, maar wordt bij ontkoppelen wél mee gewist: anders
  blijft er een sleutel achter die betalingen kan versturen vanaf de node.
- **Opt-in**: geen sleutel betekent geen meting en dus geen melding. Een 403,
  een onbereikbare node of een onverwacht antwoord leveren allemaal `None` op;
  dan gebeurt er niets en blijft een bestaande melding staan. Een storing mag de
  waarschuwing niet stilletjes opruimen.
- **Waar de melding landt**: als rij **"Bitcoin-ruimte"** in het
  koppeling-statusblok van de dagelijkse digest-mail
  (`core/services/integration_health.py`), plus de niet-wegklikbare bel in de
  backoffice. Bewust NIET op het kassascherm: dat moet rustig blijven, en de
  bakker leest zijn mail. Rood onder `BITCOIN_INBOUND_LOW_SATS` (450.000 sats,
  ruwweg EUR 250) en bij een vol kanaal.
- **Drempel voor de bel**: `BITCOIN_INBOUND_THRESHOLD_EUR` (EUR 250). Die melding
  staat in euro, omgerekend met de koers die BTCPay bij het aanmaken van de
  invoice meegaf. Die koers staat niet in de invoice zelf (geverifieerd), alleen in de
  payment-methods-respons, dus hij wordt daar meteen bewaard in
  `Payment.metadata` onder `btc_rate_eur`.
- **Uitrol-tip**: maak de sleutel in BTCPay eerst met alleen "View lightning
  node" en kijk of `/channels` werkt; geeft dat 403, dan pas "Use lightning
  node". Dat scheelt mogelijk het hele verstuurrecht.
- **Invullen doe je op de koppelkaart**, in een eigen blokje onder de
  status (Instellingen > Betalingen). Bewust een apart formulier naast het
  koppelformulier: dat laatste is alles-of-niets en verschijnt alleen zolang er
  nog geen koppeling is. Stond de node-sleutel daarin, dan kon een al gekoppelde
  bakker hem niet kwijt zonder eerst te ontkoppelen, en ontkoppelen wist juist
  alle vier de koppelvelden. Leeg opslaan trekt de sleutel in; dat is een
  geldige actie, want deze sleutel mag meer dan de koppelsleutel.

## Buiten scope v1

Backoffice-betaalverzoek en automatische refunds (v1 = handmatig). Zie het plan
voor de volledige scope-lijst.

De **kassa** valt hier sinds 19 aug 2026 niet meer onder: aan de toonbank en bij
het afhalen kan met bitcoin betaald worden, via Lightning. De klant scant een QR
met zijn eigen wallet; de betaalcode staat rechtstreeks in de QR, niet een link
naar een betaalpagina. Zie `kassa-pos.md` (secties "Bitcoin (Lightning) aan de
toonbank", "Bitcoin tegen een afhaal-order" en "Als de bitcoin-ruimte opraakt").

Ook het **retry-pad in de webshop** kent bitcoin sinds die datum: de
mislukt-pagina biedt een keuze tussen iDEAL en bitcoin in plaats van
onvoorwaardelijk iDEAL. Bewust een keuze, want faalde bitcoin, dan wil de klant
juist kunnen uitwijken. Zelfde patroon als de factuur-betaalpagina: een Form aan
de buitendeur, de methodes vers bepaald bij de klik, een eigen rem op de
bitcoin-tak en de doorstuurpagina vanwege de CSP
(`shop/views/status.py::payment_retry`).

Facturen vallen hier niet langer onder: een klant kan sinds 26 jul 2026 een
factuur met bitcoin betalen via een eigen betaalpagina per factuur, die dezelfde
poorten, webhook en settle-machinerie gebruikt. Zie
[bitcoin-factuur-betaling.md](bitcoin-factuur-betaling.md).

## E2e-verificatie (feature-server, 23 jul 2026)

Doorlopen met tenant `testbakker-feature` (niet-demo) tegen de echte node
(store "korenschoof" op https://pay.madeflow.nl):

- Koppelkaart: koppelen met live key-verificatie, activity-log
  `btcpay_connected`. Onderweg een echte bug gevonden en gefixt: de
  verificatie GET'te `GET /stores/{id}` dat `canviewstoresettings` eist,
  terwijl de key bewust alleen invoice-rechten heeft; nu verifieert hij
  tegen de invoice-lijst (fix `e629e6ff`).
- Checkout (mobiel, Safari): bitcoin-optie zichtbaar via de drievoudige
  gate incl. echte health-check; bestelling KRS-2026-0103 (EUR 3,50)
  geplaatst; BTCPay-pagina laadt op het publieke domein.
- Settle: `InvoiceSettled`-webhook -> HMAC + server-side herverificatie ->
  Payment paid -> order processing -> bevestigingsmail -> dagomzet EUR 3,50
  onder split-sleutel "bitcoin". Aantekening: de betaling zelf is via
  BTCPay's "mark as settled" gesimuleerd (`additionalStatus: Marked`); de
  Lightning-route faalde destijds en on-chain testfees waren zonde. De
  geldontvangst zelf is BTCPay-native.
- Lightning met echt geld bewezen op 19 aug 2026, na het aanzetten van de hop
  hints (zie Infra-randvoorwaarden): invoice `3sHC4kH1pyRtd7j1DJFjyb`
  (EUR 1,00) settled via Lightning, preimage `7ae58e16...1a0aa21`, alle vier
  de webhooks afgeleverd op prod. Dat was meteen de eerste echte
  Lightning-ontvangst op de node. De oorspronkelijke verdachte, ontbrekende
  inbound liquidity, was het niet: er stond 1.510.546 sats inbound klaar.
- Checkout Appearance van de store staat in Korenschoof-stijl (logo, brand-kleur
  #ccbc83, NL, on-chain default, auto-redirect na betaling).
