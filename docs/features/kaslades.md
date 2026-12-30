# Kaslades

Levende feature-doc bij `docs/plans/PLAN_KASLADES.md` (mockup: `docs/plans/PLAN_KASLADES_MOCKUP.html`).

Contant geld wordt per la gevolgd: aan de kassa gaat het in de la van het toestel, bij het afhalen in de la van de locatie. Een bakkerij heeft altijd één standaardla, "Kassalade". Een bakker met één la merkt er daardoor niets van: alles valt in de standaardla. De omzet en de btw blijven per locatie; alleen het contant wordt per la gesplitst (keuze eigenaar 1 dec 2026, 1a).

## Model (COMMIT_1)

Alles staat in de kassa-app (`kassa/models_kaslade.py`). De kassa-app hangt al af van orders en payments, dus die krijgen geen verwijzing naar de kassa en de migraties krijgen geen kringverwijzing.

- `Kaslade`: bakkerij, naam, actief, standaard. Per bakkerij is precies één la de standaardla (unieke voorwaarde); `standaard_la(tenant)` maakt hem bij het eerste gebruik.
- `KassaTrustedDevice.kaslade`: de la van een kassatoestel. Leeg betekent de standaardla.
- `KasladeLocatie`: per afhaallocatie de la voor contant bij afhalen, één regel per locatie. Zonder regel geldt de standaardla (keuze 2a).
- `la_voor_toestel(device)` en `la_voor_locatie(tenant, location)` geven de la die geldt, met de standaardla als terugval.

## La van een contante betaling (COMMIT_2)

- `BetalingKaslade` (kassa-app, één per betaling) legt de la vast als het toestel bekend is: `leg_la_vast(order, toestel)` wordt aangeroepen na afrekenen aan de kassa (`checkout_counter_sale`, ook bij een herhaalde klik) en aan tafel (`tafelplan`). Pin en andere betaalwijzen krijgen geen la.
- `la_van_betaling(payment)`: eerst wat vastgelegd is, anders de la van de afhaallocatie van de bestelling (`KasladeLocatie`), anders de standaardla. Oude betalingen en contant dat in de backoffice is vastgelegd, vallen zo vanzelf goed (keuze 3a).
- Afhalen aan de kassa (`settle_pickup`) kent nog geen toestel. Contant daar volgt de la van de afhaallocatie.

## Tellen per la (COMMIT_3a: rekenwerk)

- `Kastelling.kaslade`: de la die geteld is. Leeg betekent een telling van vóór de lades, en die hoort bij de standaardla.
- Alle functies van de kassatelling nemen een optionele `kaslade`: `systeem_kasgeld`, `kasgeld_betalingen`, `kasgeld_teruggaven`, de balie-retouren, `volgende_telling`, `vergrendel_ketting`, `sla_telling_op`, `periode_venster` en `eerdere_tellingen`. Zonder la werkt alles zoals voorheen, over de hele bakkerij.
- `in_la(qs, la, pad)` in `kaslade_betaling.py` beperkt betalingen (en via `pad="payment__"` teruggaven) tot een la, in één query. Een niet-standaard la neemt wat vastgelegd is, en zonder vastlegging wat via de afhaallocatie bij die la hoort. De standaardla neemt alles wat niet bij een andere actieve la hoort.
- Elke la heeft een eigen ketting (`startbedrag(n+1) = restbedrag(n)` per la). Het slot blijft de bakkerij-rij, zodat twee tellingen tegelijk nooit door elkaar lopen.
- Balie-retouren gaan naar de la van de betaling van de order; een order zonder betaling in een andere la hoort bij de standaardla.

## Tellen per la: scherm (COMMIT_3b, deel 1)

- Zowel het telscherm in de kassa als dat in de backoffice vraagt "Welke la tel je?" (`templates/kastelling/_la_keuze.html`), maar alleen bij meer dan één actieve la. Kiezen laadt het scherm opnieuw voor die la (`?la=`), omdat periode, startbedrag en kasgeld per la verschillen. De keuze gaat met de opslag mee als verborgen veld `la`.
- `gekozen_la(request, tenant)`: eerst de keuze op het scherm, anders de la van dit kassatoestel, anders de standaardla. Met maar één la is de uitkomst `None` en werkt alles zoals voorheen.
- `vorige_telling_id(tenant, la)`: de ketting van die la. Een la zonder telling vraagt om een beginstand, net als de allereerste telling.

## Lades beheren: Instellingen > Kassa (COMMIT_3b, deel 2)

- Blok "Kaslades" (`templates/settings/_kassa_kaslades.html`, opgenomen in `_tab_kassa.html`) volgens de mockup. Per la een kaart met de toestellen, de afhaallocaties waarvan het contant in deze la gaat, en de laatste telling met het verschil. Met één la staat er alleen "Kassalade" en de knop om een la toe te voegen.
- Acties in `KassaSettingsView` (alleen de eigenaar, zoals het hele tabblad): `kaslade_nieuw` (naam), `kaslade_koppel` (per toestel en per afhaallocatie een la, leeg = standaardla; het formulier krijgt alleen velden voor de eigen toestellen en locaties) en `kaslade_uit`.
- `kassa/services/kaslades_beheer.py`: `maak_la`, `koppel` en `zet_uit`. Uitzetten weigert de standaardla, en een la waarin volgens MadeFlow nog geld zit (`geld_in_la`: het restbedrag van de laatste telling plus het contant sindsdien). De melding noemt het bedrag. Na het uitzetten vallen de toestellen en locaties terug op de standaardla. Elke actie staat in het activiteitenlog.

## Dagomzet: contant per la (COMMIT_4a)

- `orders/services/daily_revenue.py`: een contante betaling uit een andere la dan de standaardla heet intern `contant@<la>` (`_contant_per_la`, via `la_van_betaling`). In `payment_breakdown` wordt dat `{"method": "contant", "amount": ..., "kaslade": "<la>"}`. Contant uit de standaardla blijft `{"method": "contant", ...}`, dus een bakkerij met één la krijgt precies dezelfde dagomzet als voorheen.
- `orders/services/accounting_entries._content_v1`: de betalingen van een boekingsregel staan per boekgroep en per la (`{"group": "contant", "amount": ..., "kaslade": "<la>"}`). Zonder la is de inhoud, en dus de vingerafdruk, ongewijzigd. De veldenversie blijft daarom 1.
- De omzet en de btw blijven per locatie (keuze 1a). Alleen het geld wordt per la gesplitst.
- Nog niet: de stekkers boeken contant uit een andere la nog in de ene kas. Totaal klopt, maar niet per la. COMMIT_4b: per la een eigen kasboeking (keuze eigenaar 1 dec, 1a).

## SnelStart: een kasboeking per la (COMMIT_4b)

`orders/services/providers/snelstart_kasla.py`. SnelStart staat in een kasboeking geen regel toe op de kasrekening van een ander kasdagboek (BOE-0075). Daarom (keuze eigenaar 1a):
- de hoofdboeking in het kasdagboek van de dagomzet zet contant uit een andere la debet op de tussenrekening `kasla_tussen` uit de inrichting, net als pin;
- per la volgt een eigen kasboeking in het kasdagboek van die la (`kasla_journals[la]`): geld ontvangen, credit de tussenrekening. Boekstuk `MF<bron>K<la>`.
- `find_list_booking` meldt een regel pas als gevonden als de hoofdboeking én alle la-boekingen er staan. `post_list_booking` plaatst alleen wat ontbreekt, de hoofdboeking eerst. Een onderbroken run boekt daardoor nooit dubbel. De la-boekingen gaan in de payload mee onder `_neven`, en die sleutel gaat nooit naar SnelStart.
- Een la zonder eigen kasdagboek (of met hetzelfde kasdagboek als de dagomzet) telt als de standaardla: zijn contant gaat gewoon in de hoofdboeking, zonder tussenrekening.
- De boekhoudspiegel telt de tussenrekening als contant.
De eindtoets van SnelStart kijkt alleen naar boekstukken `MF<getal>` in het dagomzet-kasdagboek; de la-boekingen staan daar niet in.

## Exact en Moneybird: contant per la (COMMIT_4c)

- **Exact** (`exact_daily_revenue._debit`): de dagomzet is één memoriaal. Contant uit een andere la komt op een eigen regel, op de rekening van die la uit de inrichting (`kasla_accounts[la]`). Er is geen extra boeking nodig. Zonder rekening weigert de stekker ("geen rekening ingesteld voor contant uit la X").
- **Moneybird** (`daily_revenue_payment_sync`): elke betaalregel krijgt een eigen sleutel, `contant@<la>` voor contant uit een andere la. Die sleutel staat in het kenmerk van de betaling (`<ref>-contant@<la>`) en in `accounting_payment_external_ids`. `payment_target` boekt hem op het grootboek van het kasboek van die la (`kasla_financial_accounts[la]`). Zonder keuze gaat hij naar de gewone kasrekening. Staat het gekozen kasboek niet meer in Moneybird, dan weigert hij. Daarvoor gaf 4a met twee lades twee keer hetzelfde kenmerk, en sloeg Moneybird de tweede betaling als "al geregistreerd" over.

## Inrichting per la (COMMIT_5)

- Een la zonder keuze telt overal als de standaardla, dus een nieuwe la breekt nooit een boeking. Bij Exact gaat zijn contant dan naar de rekening voor contant, bij Moneybird naar de gewone kasrekening (nog wel als eigen betaling `contant@<la>`, zodat het kenmerk uniek blijft), en bij SnelStart in de hoofdboeking.
- `SetupFacts.lades`: de actieve lades naast de standaardla (`accounting_setup_kasla.lades_voor_inrichting`).
- De keuze per la staat sinds 10c (2 dec 2026) in de geldstap van de boekhoudwizard (`kasla_<id>`, en bij SnelStart `kasla_tussen`); de stekker levert `{"kasla": {la: waarde}, "kasla_tussen": ...}` aan `save_setup`. Het oude `AccountingSetupForm` is weg.
- SnelStart bewaart dat als `kasla_journals` en `kasla_tussen`. De toets eist een actief kasdagboek, en als een la een eigen kasdagboek heeft ook een bruikbare tussenrekening zonder btw.
- Exact bewaart het als `kasla_accounts`. De toets eist een tussenrekening, net als voor contant: geen kas- of bankrekening (type 10 of 12).
- Keuzes voor een la die niet meer actief is, vallen bij opslaan weg.
- De geldstap vraagt dit alleen als er naast de standaardla lades zijn. Het blok op de inrichtkaart (`_inrichtkaart_kaslades.html`) is weg (10c).
- **Moneybird**: per la een kasboek in de geldstap van de wizard (10c1, 51185cb68), opgeslagen onder `kasla_financial_accounts`. De kaart "Kasboek voor de dagomzet" en `BoekhoudingForm.kasla_keuzes()` zijn weg.

## Kastelling op de boekingenlijst (COMMIT_6a)

- `AccountingEntry.KIND_CASH_COUNT = "cash_count"`: een telling wordt een boekingsregel. Bron is het id van de telling.
- Twee unieke sleutels (tenant, bron, volgnummer): één voor dagomzet en correcties, één voor tellingen. Een telling mag zo hetzelfde nummer hebben als een dagomzet-rij.
- `AccountingListQuerySet.dagomzet()` en `.kastellingen()` werken op regels en op pogingen. Elke bestaande vraag naar de lijst die een bron als dagomzet leest, loopt via `.dagomzet()`. Dat zijn de bezorging, de wachtende regels, de eindtoets, het teruglezen, ontkoppelen, opnieuw koppelen, verklaren, hertellen en het rapport.
- Pogingen per pakket zonder bron (de rem, het slot op een dagboek, `_coupling_was_running`) tellen tellingen gewoon mee.
- Migratie 0124 zet op SQLite de trigger terug die UPDATE weigert, want het wisselen van de constraint bouwt daar de tabel opnieuw op.

## Telling vastleggen (COMMIT_6b)

- `orders/services/accounting_entries_kastelling.record_kastelling_entry(telling)` legt een regel vast met de inhoud `{"kaslade", "afdracht", "verschil", "restbedrag"}`. `kaslade` is leeg voor de standaardla. De boekdatum is de teldag.
- Een telling verandert nooit, dus ze krijgt hooguit één regel met volgnummer 1. Bij een tweede keer blijft alles `unchanged`.
- Een telling krijgt alleen een regel als hij valt op of na `AccountingConfig.tellingen_vanaf` en op of na `list_from`. `tellingen_vanaf` staat standaard op het moment van aanmaken. Bij bestaande koppelingen is dat het moment van migratie 0125 (keuze 3a: nooit met terugwerkende kracht).
- Een telling zonder afdracht en zonder verschil krijgt geen regel.

## Telling versturen (COMMIT_6c)

- `orders/services/accounting_delivery_kastelling.deliver_kastelling` doet één poging zoals bij de dagomzet: vastleggen en "gestart" onder het slot, dan buiten de transactie opzoeken en pas boeken als hij er niet staat (`_send` van de dagomzet via `_CashCountDoor`), dan de afloop. De pogingenrijen, de rem en "onbekend" werken hetzelfde. Er staan geen statusvelden op de telling: de staat staat in de pogingen.
- Een pakket boekt tellingen met `build_cash_count_booking`, `find_cash_count_booking`, `post_cash_count_booking` en `cash_count_setup_missing`. Een pakket zonder die functies doet niets (`books_cash_counts`).
- `tellingen_te_versturen(config, include_refused=...)`: tellingen vanaf `tellingen_vanaf` zonder regel, zonder poging, "mislukt" of "onbekend".
- Nachtrun (`generate_daily_revenue._sync_pending`): als de dagomzet vanaf de lijst gaat en de run niet is gestopt, volgen daarna de tellingen (keuze 2a).

## SnelStart boekt de telling (COMMIT_6d)

- `orders/services/providers/snelstart_kastelling.py` maakt per telling één kasboeking met boekstuk `MFT<telling>`. Die komt in het kasdagboek van de la (`kasla_journals`), anders in dat van de dagomzet.
  - De afdracht gaat debet op kruisposten en verlaat de kas.
  - Een tekort gaat debet op kasverschillen en verlaat de kas. Een overschot gaat credit op kasverschillen en komt in de kas.
  - `bedragUitgegeven` of `bedragOntvangen` is het saldo van die twee.
- Opzoeken en boeken gaan via dezelfde aanroepen als de dagomzet (`GET/POST /kasboekingen`). Er komen geen scopes bij.
- Inrichting: `kruisposten_account` en `kasverschil_account`, in de geldstap van de wizard (het blok op de inrichtkaart is weg sinds 10c). Ze zijn niet verplicht voor de dagomzet. Zonder die twee meldt `cash_count_setup_missing` wat er ontbreekt, en boekt MadeFlow geen tellingen.
- De eindtoets van de maand (`^MF\d+$`) telt `MFT` en de la-boekingen `MF<n>K<la>` niet mee. De toets voor tellingen komt in COMMIT_7.

## Exact boekt de telling (COMMIT_6e)

- `orders/services/providers/exact_kastelling.py` maakt per telling een kasboeking in het kasboek van de dagomzet (sinds PLAN_EXACT_KASBOEK, 7 dec 2026; daarvoor een memoriaal met boekstuknummer `CASH_COUNT_NUMBER_BASE` plus het id). De afdracht gaat de kas uit naar de rekening "afdracht naar de bank" (sleutel `kruisposten_account`), een tekort de kas uit en een overschot de kas in op kasverschillen. Exact kiest het nummer; MadeFlow vindt de telling terug op het kenmerk `[MFK <id van de telling>]` in de omschrijving. Eén kasboek voor alle lades: de la van de telling doet er bij Exact niet toe.
  - De dagomzet weigert nummers vanaf 80.000.000.
  - De eindtoets slaat die nummers over.
- De kas is de rekening waarop de dagomzet contant zet: die van de la, anders de rekening voor contant. Afdracht: debet kruisposten, credit kas. Een tekort gaat debet op kasverschillen, een overschot credit.
- Inrichting: dezelfde twee rekeningen als bij SnelStart. Geen kas- of bankrekening, want die mogen niet in een memoriaal.

## Meldingen en verslag (COMMIT_6g)

- `accounting_delivery_kastelling.kastelling_lines(config)` staat in het nachtverslag (`delivery_lines`). Het meldt één regel als de inrichting niet af is en er tellingen wachten, en per telling een regel als die mislukt, onbekend of geweigerd is. Een telling die nog geen poging had, meldt het niet.
- `snelstart_verslag`: de dagomzet telt alleen pogingen van dagomzet en correcties. Daaronder staat een eigen regel voor kastellingen (aangekomen, geweigerd).

## Moneybird: tellingen via een eigen ingang (PLAN_MONEYBIRD_KASTELLINGEN)

Moneybird blijft buiten de afspraak van ADR-0022 (`uses_contract` is onwaar); de dagomzet, facturen en betalingen lopen zoals ze liepen. Alleen de tellingen gaan via de lijst (keuze eigenaar 2 dec 2026, 1a).

- `registry.cash_count_provider_for(config)`: wie de tellingen boekt. Eerst `_CASH_COUNTS` (pakketten buiten de afspraak), anders `provider_for`.
- `accounting_delivery_kastelling.books_tellingen(config)`: de poort voor nachtrun en verslag. Onwaar zonder ingangsdatum van de lijst, of als het pakket de vier telfuncties niet heeft.
- `tellingen_te_versturen` begint, net als `_in_scope`, bij `tellingen_vanaf` én de ingangsdatum van de lijst; een telling daarvoor wacht dus niet eeuwig in het verslag.
- Nachtrun (`generate_daily_revenue._sync_pending`): de tellingen gaan elke nacht, ook op een dag dat een wekelijkse of maandelijkse dagomzet wordt overgeslagen. Niet bij "off" of na een gestopte run. `_deliver_kastellingen` leest de koppeling vers uit de database (koude blik 4 dec): de dagomzet kan het Moneybird-token net ververst hebben, en een al gebruikt refresh-token zou de koppeling als verbroken melden.
- Verslag (`delivery_lines`): bij een pakket buiten de afspraak alleen de tellingregels; niets als de koppeling uit staat, één regel met het aantal bij handmatig.
- Het memoriaal (`orders/services/providers/moneybird_kastelling.py`, `MoneybirdCashCounts` in `registry._CASH_COUNTS`): per telling één `general_journal_document`, kenmerk `MFT<telling>`. Afdracht debet kruisposten en credit kas; tekort debet kasverschillen en credit kas; overschot andersom. De kas is het grootboek van het kasboek van de kassalade (`kasla_financial_accounts`), anders dat van de dagomzet (`cash_financial_account_id`).
  - Opbouwen gebruikt alleen de rekeningen die al in `credentials` staan: het draait met de telling op slot, dus geen aanroep naar Moneybird.
  - Opzoeken op boekdatum en kenmerk (maximaal 100 per dag, anders "niet verstuurd"); twee treffers is weigeren. Geen eigen herhaling: 401/403 geen toegang, 429 niet verstuurd (de run stopt), 5xx of time-out bij boeken onbekend, andere 4xx geweigerd.
  - Inrichting: `kruisposten_ledger_id` en `kasverschil_ledger_id` in `credentials`, twee verschillende grootboeken die niet bij een kasboek of bank horen. De eigenaar kiest ze in de boekhoudwizard, stap geld (`moneybird_plug.py`, zelfde velden als Exact en SnelStart); de kaart op de tab bestaat sinds 10c3a niet meer.
  - Proef 3 dec 2026 in de testadministratie: Moneybird neemt een memoriaal op een kasboek-grootboek aan, en het kassaldo daalt op de cent.
  - Proef van begin tot eind (4 dec 2026, testadministratie, echte code): telling vastgelegd, memoriaal geboekt en "aangekomen", de tweede nacht niets te doen, teruggelezen bedragen gelijk aan de boeking. Moneybird neemt een tweede memoriaal met hetzelfde kenmerk zonder klagen aan: opzoeken vóór boeken is de enige rem, en `find` weigert bij twee treffers. Een gesloten boekperiode is niet beproefd (dat zou de testadministratie zelf veranderen); dan verwacht de code een 4xx, dus "geweigerd".
- Overstap Korenschoof: de bankregel van een kasstorting gaat op Kruisposten, niet op de kassa; de productowner boekt stortingen niet meer via de Telegram-knop in `~/bank` (besluit 4 dec 2026). Een storting van een telling van vóór 1 dec 15:41 hoort nog op de kassa. Tot de twee rekeningen gekozen zijn meldt het nachtverslag dat tellingen op de inrichting wachten.

## Spiegel voor de kas (COMMIT_7)

- `orders/services/accounting_mirror_kas.py` controleert alleen lezend:
  - per telling of hij in zichzelf sluit (verwacht, verschil en rest);
  - de ketting per la;
  - of het contant in de dagomzet over de periode gelijk is aan `systeem_kasgeld`.
  - `toets_ketting` telt de verschillen over de hele ketting op, want geld aan de rand van een periode kan schuiven.
- `mirror_accounting --tellingen` drukt die toets af. Met `--boek` (en de proefdag in de cron) bootst `replay_telling` de tellingen met die dag als periode-einde na in SnelStart Test, geteld op het moment van nabootsen. De nachtrun boekt ze daarna als kastelling. Daarvoor moeten kruisposten en kasverschillen in de inrichting van SnelStart Test gekozen zijn.
- Uitslag op de echte Korenschoof-gegevens (1 dec 2026, alleen gelezen op de server):
  - Alle 11 tellingen sluiten in zichzelf en de ketting is heel.
  - Sinds 10 november (tellingen 9, 10 en 11) is het contant in de dagomzet precies gelijk aan de telling.
  - Daarvoor zijn er centverschillen (-0,04 tot +0,03) en één keer -2,03 (telling 2, 10 t/m 28 sep). Over de hele ketting is dat samen -2,10.

## Les uit de volledige suite op Postgres (1 dec 2026)

- `record_kastelling_entry` neemt het slot op de telling zonder `select_related("kaslade")`. PostgreSQL weigert `FOR UPDATE` op de lege kant van een outer join; SQLite merkte dat niet.
- `BetalingKaslade`-queries zijn gescoopt op de bakkerij (`tenant=`), ook al is de betaling uniek.
- Het aantal tenant-modellen in `audit_checks/tenant_scoping.py` is 165 (Kaslade, KasladeLocatie, BetalingKaslade).

## Woordkeus: kassalade (1 dec 2026)

Alles wat de bakker leest, zegt "kassalade" (meervoud kassalades, "standaardkassalade"), nooit "la" (keuze eigenaar 1a). Dat geldt voor de schermen, de meldingen, de foutmeldingen van de inrichting en de omschrijving van de SnelStart-boeking. Namen in de code (`kaslade`, `la`) blijven zoals ze zijn. De bestaande teksten van de kassatelling zijn mee omgezet, in het manifest en in de vier catalogi; de vertalingen in en/de/fr bleven gelijk.
