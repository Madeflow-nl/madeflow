# ADR-0020: Een pinpoging is aanbieder-neutraal; een aanbieder is alleen een stekker

- **Status**: Geaccepteerd
- **Datum**: 2026-11-21
- **Context**: Plan `docs/plans/archive/PLAN_PINTERMINAL_NAAD.md` (eerste deel van `PLAN_CCV_PINTERMINAL.md`). Een klant met CCV-terminals moet eind februari 2027 kunnen pinnen via de kassa, en de eigenaar wil daarna ook andere aanbieders (Adyen) kunnen aansluiten.

## Context

De kassa stuurt de pinterminal nu overal rechtstreeks via Mollie aan. Starten zit in
`payments/services_terminal.py` (`create_pos_payment`), herstel na een onzekere poging in
`payments/services_terminal_intent.py`, stoppen in `kassa/services/pin_sale.py`
(`_stop_pos_payment_at_mollie`) en de statuscheck in `kassa/views_pin_terminal.py` (`pin_status`).
Een tweede aanbieder zou al die plekken opnieuw moeten raken.

Wat een pinbetaling ís staat nergens als één geheel. De stand zit verspreid over drie velden
(`Payment.status`, `provider_creation_status`, `pos_set_aside_at`), de regels over geld staan in
losse docstrings, en "wat gebeurt er met de bestelling als het geld binnen is" bestaat twee keer:
in `PaymentService.process_webhook` en, licht afwijkend, in `_settle_order_after_payment` voor
bitcoin. Zonder gedeeld model worden CCV en Adyen kopie drie en vier.

Er is ook geen geschiedenis. Elke statuscheck overschrijft `Payment.metadata`; bij een geschil is
niet terug te zien wat de aanbieder wanneer zei, en niets houdt een onmogelijke sprong tegen.

De neutrale bouwstenen bestaan deels al: `payments/payment_intent.py` (reservering, gedeeld met
incasso), het terminalslot in `reserve_pos_intent`, het opzij zetten, en de `/api/pin/*`-contracten
van de kassa. Precedent voor een aanbieder-resolver is ADR-0012 (mail).

## Beslissing

### Regel 1: één model van de pinpoging

Een pinpoging is altijd in precies één toestand, afgeleid uit de bestaande velden (geen nieuwe
statuskolom):

| Toestand | Betekenis | Opgeslagen als |
|---|---|---|
| gereserveerd | lokaal vastgelegd, aanbieder nog niet gesproken | `pending` + `reserved` |
| onzeker verstuurd | verstuurd, antwoord kwam niet terug; herneembaar met dezelfde sleutel | `pending` + `ambiguous` |
| op de terminal | aanbieder heeft de opdracht, wacht op de kaart | `pending` + `submitted` (of legacy met kenmerk) |
| mens moet kijken | aanbieder weet de uitkomst zelf niet | `pending` + `pos_needs_human_at` gevuld, en opzij gezet (sinds de CCV-koppeling) |
| betaald | geld is binnen; eindpunt | `paid` |
| mislukt | geweigerd, of definitief afgewezen bij het versturen | `failed` |
| ingetrokken | bewezen ingetrokken bij de aanbieder | `cancelled` |
| verlopen | aanbieder liet hem verlopen | `expired` |

"Opzij gezet" is geen toestand maar een vlag op een levende poging: de kassa wacht er niet meer
op, het geld kan nog landen.

### Regel 2: een aanbieder doet één van zeven uitspraken

`OPEN`, `AUTHORIZED` (geld toegezegd), `PAID`, `FAILED`, `CANCELLED`, `EXPIRED`, `NEEDS_HUMAN`.
Elke stekker vertaalt de statussen van zijn aanbieder hiernaar. Een status die de stekker niet
kent is `OPEN`: onbekend telt als levend.

### Regel 3: zeven regels over het geld, voor elke aanbieder

1. Betaald is een eindpunt en wordt nooit overschreven.
2. Een poging sterft alleen op positief bewijs van de aanbieder. Onbekend, onleesbaar of
   time-out is levend.
3. Een onzekere verzending wordt nooit als afgewezen geboekt; dat opent de bestelling voor een
   tweede afschrijving. Of een fout definitief of onzeker is beslist de stekker, niet de neutrale
   code op een HTTP-status.
4. Dezelfde sleutel is dezelfde poging; hooguit één levende poging per bestelling en per terminal.
5. Lokaal wordt nooit ingetrokken wat bij de aanbieder nog leeft; lukt intrekken niet, dan opzij.
6. Opzij is geen einde: komt het geld alsnog, dan landt het.
7. Wat er met de bestelling gebeurt bij betaald of dood is voor elke aanbieder hetzelfde en staat
   op één plek.

Elke regel wordt door een test bewaakt, en elke stekker moet dezelfde contracttest halen.

### Regel 4: de naad ligt onder de beslissingen

Alles wat beslist (mag dit starten, is dit dood, mag dit geannuleerd, wat gebeurt er met de
bestelling) staat boven de naad en bestaat één keer. Een stekker vertaalt alleen: sessie openen
(fail-closed zonder eigen sleutel), opdracht versturen, uitspraak lezen, intrekken proberen. De
keuze van de stekker volgt uit `MollieTerminal.provider`; een onbekende waarde is
`ImproperlyConfigured`, er wordt nooit stil teruggevallen op een andere aanbieder.

### Regel 5: logboek en één deur voor overgangen

Elke overgang van een pinpoging loopt via één functie, die de overgang toetst aan een tabel van
toegestane overgangen en één regel vastlegt in een logboek dat alleen kan groeien: het model
weigert wijzigen en verwijderen, de database weigert elke UPDATE. Verwijderen blokkeert de
database niet, omdat het wissen van een hele tenant de regels moet meenemen. De koppeling met
de betaling is geen databaserelatie, zodat het logboek blijft staan als een verlaten betaling
wordt opgeruimd. Het logboek bevat toestanden, de uitspraak, de bron
en het kenmerk van de aanbieder; geen kaart-, klant- of ruwe antwoordgegevens.

De tabel is afgeleid uit de code van nu. Betaald verlaten wordt geweigerd. Elke andere overgang
buiten de tabel wordt bij invoering gemeld en niet geweigerd; weigeren volgt pas na vier weken
productie zonder melding. Het schrijven van een logboekregel mag een betaling nooit tegenhouden.

### Regel 6: namen en kenmerken

`MollieTerminal` wordt niet hernoemd: de FK vanuit `KassaTrustedDevice.selected_terminal` en de
instellingenschermen hangen eraan. `mollie_terminal_id` is feitelijk het terminal-id van de
aanbieder. Mollie houdt `Payment.mollie_payment_id` (uitbetaling en rapportage hangen eraan). Elke
volgende aanbieder gebruikt het neutrale paar `Payment.pos_provider` + `Payment.pos_reference`;
die velden komen met de eerste aanbieder die ze nodig heeft.

### Regel 7: wat per aanbieder blijft

Webhook, opruimtaak, terminal-discovery, instellingen en boekhouding blijven per aanbieder. De
bestaande Mollie-paden daarvoor (`webhook_view`, `adopt_lost_pos_response`,
`check_pending_payments`, `close_expired_pos_payment`, `discover_terminals`) filteren al op het
Mollie-kenmerk en raken een andere aanbieder niet.

### Derde stekker: Pin Vandaag (aanvulling 26 nov 2026)

Pin Vandaag (REST API v2, eerst voor CCV-terminals) is de derde stekker. Twee verschillen met Mollie en
CCV raken de naad:

1. **Geen idempotentie en geen zoekfunctie op de eigen referentie.** Een onzekere start kan niet
   veilig worden herhaald met dezelfde sleutel, en een vergeten opdracht is achteraf niet terug te
   vinden op onze referentie. Wel geeft `last_transaction` de laatste transactie op de terminal, met
   onze referentie.
2. **Callback zonder handtekening, één keer.** De ingang gebruikt een geheim per betaling in het pad en
   leest altijd zelf de status; de body is alleen een trigger.

Daarom krijgt het protocol een attribuut `ambiguous_policy` en een methode `resolve_ambiguous`:

- `"set_aside"` (Mollie, CCV): het bestaande gedrag van `recover_ambiguous_pos_intents`, ongewijzigd.
- `"check_last_then_set_aside"` (Pin Vandaag): vóór een nieuwe start op die terminal eerst
  `resolve_ambiguous`. Staat de onzekere opdracht als laatste transactie op de terminal, dan wordt hij
  geadopteerd; anders volgt het bestaande opzijzet-pad. Niet blokkeren: de terminal neemt toch maar één
  betaling tegelijk, en een kassier in een drukke winkel wacht niet. Geen afwijzing op leeftijd.

Een Pin Vandaag-pin krijgt de bestaande betaalwijze `"ccv"` (label "Pin (extern)"): beide komen buiten
Mollie om binnen. Zie `docs/features/pinvandaag-pinterminal.md`.

## Alternatieven overwogen

1. **Per aanbieder een eigen pinflow naast die van Mollie**. Afgewezen omdat slot, idempotentie en
   herstel na een onzekere poging dan per aanbieder nagebouwd worden; daar ontstaan dubbele
   afschrijvingen, en de kassa moet per aanbieder weten welk pad geldt.
2. **Een dunne naad: alles vanaf de eigen-sleutelcheck de Mollie-adapter in**. Kleinere wijziging,
   maar de geldveiligheid zit dan onder de naad en moet door elke volgende stekker gekopieerd
   worden. Afgewezen omdat `payment_intent.py` en `reserve_pos_intent` al neutraal zijn.
3. **Een opgeslagen toestandskolom in plaats van een afgeleide**. Niet gekozen omdat dat een
   datamigratie en een tweede waarheid naast `status` geeft; het logboek legt de geschiedenis vast
   zonder de stand te verdubbelen.
4. **Meteen weigeren van elke overgang buiten de tabel**. Afgewezen voor de invoering omdat een
   vergeten pad dan een echte betaling tegenhoudt; eerst melden, weigeren na bewijs uit productie.
5. **Een kolom per aanbieder voor het kenmerk** (zoals `btcpay_invoice_id`). Afgewezen omdat elke
   volgende aanbieder dan het model en alle filters raakt.

## Gevolgen

**Positief**
- Een nieuwe aanbieder is één stekker plus zijn eigen webhook en instellingen; de kassa en de
  regels over geld veranderen niet.
- Van elke pinpoging is terug te zien wat er wanneer gebeurde en wat de aanbieder zei.
- De regels over geld staan op één plek en worden per stekker afgedwongen door de contracttest.

**Negatief / risico**
- De verbouwing raakt code die gedeeld is met incasso en online betalingen (`payment_intent.py`,
  `process_webhook`).
- Mollie's statuscheck loopt voorlopig nog via `process_webhook` en niet via lezen plus neutraal
  landen; er zijn tijdelijk twee wegen naar "betaald".
- De vorm is getoetst aan één tweede aanbieder (CCV), op basis van een samenvatting van hun
  documentatie.

**Mitigaties**
- Nul gedragswijziging als eis: geen bestaand testbestand wijzigt, en een ijkpunt legt elke
  aanroep naar Mollie byte voor byte vast op de oude code.
- Alle migraties additief, zodat de vorige versie op het nieuwe schema draait en terugdraaien geen
  datastap vraagt.
- Uitrol eerst op de testbakkerij in Mollie-testmodus, dan productie met de eigenaar bij de
  terminal.

**Open**
- Opgelost met de CCV-koppeling (november 2026): `cancel_pin_for_table`, de statuscheck, annuleren
  en opzij zetten zoeken een lopende pin met één neutraal filter (`HAS_PROVIDER_REFERENCE_Q` in
  `payments/models.py`). Een rij zonder kenmerk wordt niet meer verkozen boven een rij met kenmerk.
- `metadata.terminal_id` is het kale terminal-id; twee aanbieders kunnen in theorie hetzelfde id
  uitgeven.
- Bitcoin heeft een eigen kopie van het landen zonder reserveringsstap; samenvoegen verandert
  gedrag en vraagt een eigen besluit.
- Meldt een aanbieder "betaald" op een poging die lokaal al verlopen of mislukt is, dan wordt dat
  nu genegeerd en alleen gelogd (`mollie_webhook_ignored_terminal_status`).
- Wat CCV's certificering van een e-journal eist is niet gelezen; het logboek heeft daarvoor een
  vrij detailveld.
- Adyen is niet nagelezen; vóór een derde stekker eerst de vorm op papier toetsen.

## Bronnen

- `docs/plans/archive/PLAN_PINTERMINAL_NAAD.md` en `docs/plans/PLAN_CCV_PINTERMINAL.md`
- `docs/features/mollie-pinterminal.md`
- `payments/services_terminal.py`, `payments/services_terminal_intent.py`, `payments/payment_intent.py`
- `kassa/services/pin_sale.py`, `kassa/views_pin_terminal.py`, `kassa/services/tafel_betalen.py`
- `payments/services.py` (`process_webhook`) en `payments/services_btcpay.py` (`_settle_order_after_payment`)
- ADR-0012 (mail provider-agnostisch): precedent voor de resolver en fail-closed bij een onbekende aanbieder
- ADR-0002 (business rule in twee lagen)
- CCV Payment API, developer.myccv.eu (geraadpleegd 21 nov 2026, via samenvatting)
