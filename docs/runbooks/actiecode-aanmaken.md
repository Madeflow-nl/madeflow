# Actiecode aanmaken

## Wanneer

Een bakkerij wil een actie "vanaf € X krijg je product Y cadeau" (bijvoorbeeld voor een
nieuwsbrief), of een korting: een vast bedrag in euro, een percentage, of een vast aantal sats
bij betalen met bitcoin. Eerste keer: GRAANBROEDERS5 bij Graanwinkel De Halm (tenant `graanwinkel`, pk 18),
vanaf € 50, 5 kg Tarwebloem Graanbroeders (product 3368), t/m 30 november 2026.
Gedrag: `docs/features/actiecodes.md`.

## Vereisten

- [ ] De release met actiecodes staat op prod (migraties `promotions.0001` en `core.0085`).
- [ ] Het cadeauproduct is actief, heeft een btw-tarief en een webshopprijs (voor de
      doorgestreepte "normaal"-prijs). Houdt het voorraad bij, dan moet er voorraad zijn.
- [ ] Voor korting: de release met actiekorting staat op prod (migraties uit
      `docs/plans/PLAN_ACTIECODE_KORTING.md`, COMMIT_1).
- [ ] Voor sats-korting: bitcoin staat aan bij de bakkerij en de BTCPay-koppeling is compleet.
      De koers komt van het openbare `GET /api/rates?storeId=<store>&currencyPairs=BTC_EUR`
      (geen extra sleutelrecht nodig). Controle: `curl "<btcpay-url>/api/rates?storeId=<store>&currencyPairs=BTC_EUR"`
      geeft een koers. Zonder koers weigert de webshop elke sats-code ("Bitcoin-korting is nu
      niet beschikbaar, probeer het later").
- [ ] Akkoord van de productowner: alle stappen op prod zijn rood.

## Stappen

### Stap 1: Vlag aanzetten (rood)

Django admin → Tenants → de bakkerij → blok "Actiecodes" → `promo_codes_enabled` aan.
Zonder vlag staat de tab niet in Instellingen en kent de webshop geen enkele code.

### Stap 2: Code aanmaken

Backoffice van de bakkerij → Instellingen → Webshop → **Actiecodes** → "+ Actiecode toevoegen":
code, wat de klant krijgt, vanaf bedrag (incl. btw, zonder verzendkosten), geldig van en tot
en met, maximaal aantal keer (leeg = onbeperkt), "Ook per post" (uit = alleen afhalen), aan.
De bakker kan dit zelf; Claude doet het alleen met akkoord.

Bij "Wat krijgt de klant" kies je de soort: gratis product, korting in euro (incl. btw),
korting in procent, of korting in sats (bij betalen met bitcoin). Alleen het veld van die soort
staat open. De korting gaat alleen van de producten af, nooit van de verzendkosten, en nooit
meer dan het productbedrag. Een sats-code zonder werkende bitcoin opslaan mag, met een
waarschuwing; klanten kunnen hem dan niet gebruiken.

Voorbeeld sats-korting: **NODERUNNERS** bij bakkerij Korenschoof: soort "Korting in sats", 2100 sats,
vanaf € 0 (of het minimum dat de bakker kiest), geldig van de startdag tot en met de einddatum van
de actie, onbeperkt of met een maximum, "Ook per post" naar keuze, aan. Bij het bestellen met
bitcoin rekent de webshop 2100 sats om met de BTCPay-koers van dat moment (bij ongeveer € 89.000
per bitcoin is dat € 1,87) en verdeelt dat bedrag over de productregels. Kiest de klant iDEAL,
dan staat de korting grijs ("Geldt bij betalen met bitcoin.") en telt hij niet mee; zo'n order
kan daarna ook alleen met bitcoin betaald worden (opnieuw betalen en kassa).

Na het aanmaken staat bij een cadeaucode "Link om te delen" met "Kopieer link"
(`https://<winkeldomein>/?code=CODE`). Wie erop klikt heeft de code ingevuld; bij "vanaf € 0"
ligt het cadeau al in het mandje en bestelt de klant met alleen het cadeau voor € 0.
Een kortingscode krijgt (nog) geen deellink; de klant tikt hem in bij het afrekenen.
Voorbeeld gratis cadeau: BROODJECADEAU bij Korenschoof (15 okt 2026), product 2786 "Broodje als
cadeautje", vanaf € 0, onbeperkt, Ook per post uit, t/m 31 december 2026; link
`https://bestellen.korenschoof.example/?code=BROODJECADEAU`.

### Stap 3: Proefbestelling (rood: echte order en betaling)

In de webshop met een test-e-mailadres: mandje onder de drempel (melding "Nog € ... tot je
gratis ..."), dan erboven (regel "Cadeau" van € 0,00), afrekenen. Bij post: verzendsoort wordt
pakket als het cadeau niet door de brievenbus past. Daarna dezelfde code met hetzelfde adres:
"Deze code heb je al eens gebruikt."

Bij een korting: regel "Actiekorting CODE  - € x,xx" boven het totaal, het totaal lager. Bij
sats: eerst iDEAL kiezen (grijze regel, "Geldt bij betalen met bitcoin."), dan bitcoin (regel
met bedrag en "(2100 sats, bij betalen met bitcoin)"), afrekenen met bitcoin. Controleer daarna
de bevestigingsmail ("Waarvan actiekorting CODE (2100 sats)") en de factuur (notitie
"Actiekorting CODE: - € x incl. btw" onder de gekorte regels).

### Stap 4: Uitzetten of afronden

Na de einddatum doet de code niets meer. Eerder stoppen: in de tab "Uitzetten". Verwijderen
kan alleen zolang hij niet gebruikt is.

## Verificatie

Read-only op prod (SELECT-rol):

```
echo "SELECT p.code, p.is_active, p.ends_at, p.max_uses, p.allows_post, count(r.id) FILTER (WHERE r.released_at IS NULL) FROM promotions_promocode p LEFT JOIN promotions_promoredemption r ON r.promo_id = p.id WHERE p.tenant_id = 18 GROUP BY p.id;" | ssh deploy@prod-server './claude-ro.sh'
```

Verwacht: per code één rij met `is_active`, einddatum (de dag na "t/m", 00:00 lokale tijd),
`max_uses` (leeg = onbeperkt), `allows_post` en het aantal niet-vrijgegeven verzilveringen,
gelijk aan "Gebruikt: n x" of "n van N" in de tab. Voor Korenschoof: `tenant_id = 1`.

Korting per verzilvering (bedrag, sats en koers zoals bevroren bij het plaatsen):

```
echo "SELECT p.code, p.kind, r.order_id, r.discount_incl, r.discount_sats, r.btc_eur_rate, r.released_at FROM promotions_promoredemption r JOIN promotions_promocode p ON p.id = r.promo_id WHERE p.code = 'NODERUNNERS' ORDER BY r.created_at DESC LIMIT 20;" | ssh deploy@prod-server './claude-ro.sh'
```

Verwacht: `kind = sats`, `discount_sats = 2100`, een koers en een `discount_incl` dat gelijk is
aan de som van `promo_discount` op de regels van die order.

## Terugdraaien

Code uitzetten in de tab, of de vlag uit. Al geplaatste orders houden hun gratis regel of hun
bevroren korting in de regels; die blijft gewoon op factuur en pakbon staan.
