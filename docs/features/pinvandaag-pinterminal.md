# Pin Vandaag-pinterminal (REST API v2)

**Status**: in aanbouw op `feature-pinvandaag-koppeling`. Alleen getest tegen een eigen nabootsing; echt
pinnen staat dicht tot `PINVANDAAG_LIVE_ALLOWED` aan staat.
**Plan**: `docs/plans/PLAN_PINVANDAAG_PINTERMINAL.md`
**Commitplan**: `docs/commitplan/pinvandaag_pinterminal/`
**Besluit**: `docs/adr/0020-pinterminal-aanbieder-neutraal.md` (sectie "Derde stekker: Pin Vandaag")

## Wat

Een bakkerij met een terminal die via Pin Vandaag loopt (eerst de Verifone P400 van CCV) rekent in de
kassa af met Pin, met hetzelfde kassagedrag als bij Mollie. MadeFlow stuurt de terminal aan via de REST
API v2 van Pin Vandaag in de cloud. Pin Vandaag zit zelf niet in de geldstroom: het geld komt via hun
acquirer (standaard Buckaroo) op de rekening van de bakkerij.

## Waarom

CCV geeft MadeFlow zonder partnerschap geen toegang en verwees zelf naar Pin Vandaag. MadeFlow wordt
partner van Pin Vandaag en biedt het pinnen aan zijn klanten aan, eerst Gelateria Ventoso (drie eigen
P400's) en Korenschoof.

## Hoe het aansluit

Pin Vandaag is de derde stekker in de stekkerdoos (`payments/terminal_providers.py`), naast Mollie en
CCV. Alles wat over geld beslist staat boven de naad en geldt voor elke aanbieder. Per aanbieder eigen:
de ingang voor meldingen, het opruimen, de instellingen.

- **Betaalwijze en boekhouding**: een Pin Vandaag-pin krijgt de bestaande betaalwijze `"ccv"` met het
  label "Pin (extern)", en daarmee de bestaande boekhoudrol. Het geld komt in beide gevallen buiten
  Mollie om binnen. Er komt geen nieuwe waarde in orders, Exact of SnelStart.
- **Sleutel**: per bakkerij, versleuteld in `TenantPaymentSettings.pinvandaag_api_key`. Geen
  platformsleutel, nooit een terugval.
- **Terminal**: een rij in `MollieTerminal` met `provider="pinvandaag"`; het terminal-ID altijd als tekst.

## De API in het kort

Base `https://rest-api.pinvandaag.com/V2`, kop `X-API-KEY`, alleen vanaf de server.

| Aanroep | Doet |
|---|---|
| `POST /instore/transactions/start` | betaling starten (terminal_id, amount in centen, callbackUrl, ownReference) |
| `POST /instore/transactions/status` | stand van één transactie, met bonnen |
| `POST /instore/transactions/stop` | afbreken; bij CCV-terminals hooguit 3 keer per transactie |
| `POST /instore/transactions/last_transaction` | laatste transactie op de terminal, met own_reference |

Statussen: started, pending (lopend), success (betaald), failed (mislukt). Elke andere status telt als
lopend: onbekend is levend (ADR-0020 regel 2).

Er is geen idempotentie: Pin Vandaag weigert een dubbele ownReference niet (schriftelijk bevestigd op
26 nov 2026). De client herhaalt nooit zelf een aanroep en gebruikt nooit een reserve-host.

## Onzekere start: eerst opvragen, niet blokkeren

Een start is onzeker als `/start` geen antwoord gaf (time-out, verbindingsfout, 5xx). Dan weten we niet
of de terminal de betaling toont. Een kassier in een drukke winkel wacht niet; de terminal zelf neemt maar
één betaling tegelijk. Daarom blokkeert de kassa niet.

De kassier ziet direct: "Kijk op de pinautomaat. Staat het bedrag erop? Laat de klant pinnen. Staat er
niets? Druk op Opnieuw."

Vóór elke nieuwe start op een Pin Vandaag-terminal waar een onzekere poging staat, vraagt de kassa één
keer `last_transaction` op:

| `last_transaction` geeft | Gevolg |
|---|---|
| onze sleutel, status success | adopteren: die bestelling is betaald; zelfde bestelling start niet opnieuw |
| onze sleutel, status started/pending | adopteren als lopend; "terminal is bezig met de vorige betaling" |
| onze sleutel, status failed | adopteren als mislukt; nieuwe start gaat door |
| iets anders (oudere, vreemde of geen transactie) | onzekere poging opzijzetten zoals bij Mollie en CCV; nieuwe start gaat door |
| aanroep faalt zelf | geen nieuwe start; nette fout |

In de stekkerdoos heet dit beleid `ambiguous_policy = "check_last_then_set_aside"` met de methode
`resolve_ambiguous`. Mollie en CCV houden `"set_aside"` en hun gedrag verandert niet.

Bekende rest: is een net afgeronde betaling pas na enkele seconden zichtbaar in `last_transaction`, dan
kan een te snelle "Opnieuw" na een geslaagde pin een tweede betaling starten. De proef aan een echte
terminal meet dat.

## Callback

`callbackUrl` krijgt per betaling een eigen willekeurig geheim in het pad; alleen de hash staat op de
betaling (`Payment.pos_callback_secret_hash`). Pin Vandaag stuurt de callback één keer, zonder handtekening
en zonder herhaling. De body is daarom alleen een trigger: MadeFlow leest altijd zelf `/status`. Gaat de
callback verloren, dan haalt de opruimtaak de uitkomst op.

## Slot op echt pinnen

Pin Vandaag kent geen aparte testsleutels. Zolang `PINVANDAAG_LIVE_ALLOWED` uit staat (standaard), geeft
`client_for_tenant` geen client, ook niet met een geldige sleutel.

## Open bij Pin Vandaag

- Terminal-ID integer of alfanumeriek (we slaan het als tekst op).
- Eén partnersleutel of een sleutel per klant.
- Wat `/start` geeft als de terminal nog bezig is.
- Of een afgeronde betaling direct in `last_transaction` staat, en of lopende betalingen er ook in staan.
- Velden en filters van de transactielijst; vervalt een gestarte betaling vanzelf.

## Buiten deze koppeling

Terugbetalen (kan volgens Pin Vandaag op CCV-terminals, retourpinnen apart te activeren), SoftPOS op de
Sunmi, iDEAL, klanten aanmelden via de API, doorfacturatie.
