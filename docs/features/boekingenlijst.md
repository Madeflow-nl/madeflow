# Boekingenlijst

Besluit: `docs/adr/0021-boekingenlijst.md`. Plan: `docs/plans/PLAN_BOEKINGENLIJST.md`.

## Wat het is

Elke dagomzet en elke correctie daarop staat eerst als regel in MadeFlow zelf. Versturen naar het
boekhoudpakket is een losse stap. Zo is altijd te zien wat verstuurd had moeten worden, ook als
het versturen mislukt of nooit begonnen is.

Een regel bevat wat de boeking bepaalt: dagomzet of correctie, de omzetdag, de boekdatum, de
locatie, en de bedragen per grootboekrubriek, btw-tarief en betaalwijze. Namen staan er niet in. Een regel wordt
nooit gewijzigd.

Facturen, creditfacturen en ontvangsten staan nog niet in de lijst; die lopen via het bestaande
pad.

## Vervangen, intrekken, vastliggen

- Verandert een dagomzet vóór de eerste verzendpoging, dan komt er een nieuwe regel die de vorige
  vervangt.
- Verdwijnt een dagomzet vóór de eerste verzendpoging (geen bestellingen meer), dan wordt de regel
  ingetrokken.
- Vanaf de eerste verzendpoging ligt de regel vast. Wat daarna verandert, wordt een correctie met
  een eigen regel.

### Ligt vast: één antwoord onder het slot

De drie plekken die kiezen tussen herberekenen en corrigeren (de dagomzet opbouwen in `daily_revenue.py`, annuleren en regels wijzigen in `daily_revenue_correction.py`) vragen het aan `hold_daily_revenue` in `orders/services/accounting_entries.py`. Die opent een transactie, neemt het slot op de dagomzet-rij, leest hem daaronder opnieuw en geeft één van drie antwoorden:

| Antwoord | Wanneer | Gevolg |
|---|---|---|
| vast | er bestaat een verzendpoging (eerst getoetst, ook als die mislukte), of de status is `synced` of `failed_permanent` | correctie |
| vrij | `pending`, `failed` of `out_of_scope` | herberekenen of samenvoegen; `out_of_scope` gaat daarbij naar `pending` |
| onbeslist | elke andere status (`skipped`, leeg) | wat die plek altijd deed |

Annuleren en regels wijzigen lezen onder het slot ook opnieuw of de bestelling nog aan deze dagomzet hangt; een tweede, gelijktijdige annulering van dezelfde bestelling doet dan niets. Een factuur die bestellingen uit meer dagen raakt neemt de dagomzet-rijen eerst in oplopende volgorde van id op slot (`lock_daily_revenues`). Voor een bakkerij zonder verzendpogingen verandert de uitkomst niet, behalve dat een rij op `out_of_scope` weer meedoet. Twee gelijktijdige annuleringen zijn getoetst met een verouderde lezing van de bestelling, niet met twee echte processen.

**Eén dagomzetrun per bakkerij tegelijk.** `generate_daily_revenue` (de functie in `daily_revenue.py`) neemt op PostgreSQL een slot per bakkerij voor de duur van de transactie (`pg_advisory_xact_lock`, geen slot op de bakkerij-rij). De nachtrun, de knop en een late bestelling kunnen dezelfde dag tegelijk opbouwen; voor een dag zonder locatie ving de unieke constraint een dubbele rij niet af. De tweede run wacht en vindt dan geen losse bestellingen meer. Gevolg van de omringende transactie: mislukt het opbouwen voor één locatie, dan wordt die dag voor de hele bakkerij teruggedraaid en neemt de volgende run hem opnieuw mee. Getoetst met twee echte verbindingen in `orders/tests_services_daily_revenue_run_lock_pg.py` (alleen op PostgreSQL).

### Ingangsdatum en startdatum

Voor een pakket dat vanaf de lijst verstuurt (`Capabilities.list_from_start`, nu Exact Online en SnelStart) is de ingangsdatum van de lijst altijd de startdatum van de koppeling. `set_books_from` zet beide. Zodra er een regel bestaat ligt de datum vast: dezelfde waarde opnieuw opslaan gaat door, een andere wordt geweigerd ("De startdatum ligt vast"). Ontkoppelen wist de startdatum en nooit de ingangsdatum; bij opnieuw koppelen zet `restore_books_from` de startdatum weer gelijk aan de ingangsdatum. Voor Moneybird verandert er niets: daar zet beheer de ingangsdatum met `boekingenlijst_start` en blijft de startdatum los. Bij uitzondering verzet beheer beide data met `python manage.py boekhouding_startdatum --tenant <slug> --vanaf <1e van een maand>`; dat is alleen een commando, geen scherm, en het wordt gelogd.

## Versturen

Alleen een pakket dat daarvoor is aangemeld verstuurt vanaf de lijst: Exact, en sinds 24 november 2026 ook SnelStart (kasboeking, zie `docs/features/snelstart-koppeling.md`). Per
poging wordt een rij bijgeschreven: gestart, en daarna aangekomen, geweigerd, mislukt of onbekend.

Elke poging begint met opzoeken of de boeking al in het pakket staat. Staat hij er met dezelfde
bedragen, dan is hij aangekomen. Zo komt er na een storing niets dubbel.

Een regel die niet is aangekomen telt nooit als geboekt. Mislukte een poging door een storing,
dan wordt hij elke nacht opnieuw geprobeerd. Weigerde het pakket de boeking, dan niet: die staat
elke nacht in de melding tot de oorzaak is weggenomen en iemand hem herkanst met de knop of door
de inrichting op te slaan. Beheer
kan ook verklaren dat een regel met de hand is geboekt. Staat de koppeling van de bakkerij uit,
dan wordt er niets verstuurd; het vastleggen gaat door.

### De verzenddeur (stap 10a)

Voor een pakket dat zich aanmeldt (`Capabilities.daily_revenue_from_list`; nog geen enkel pakket, Exact volgt in stap 11) verstuurt MadeFlow de dagomzet vanaf de lijst. De afspraak per pakket kent daarvoor drie vragen: de boeking opbouwen uit een regel (`build_list_booking`), opzoeken (`find_list_booking`) en boeken (`post_list_booking`), en drie fouten die het pakket moet onderscheiden: geweigerd (`DeliveryRefused`, met "geen toegang" apart), niet verstuurd (`DeliveryNotSent`) en geen antwoord (`DeliveryNoAnswer`).

- **Staat en keuze** (`orders/services/accounting_delivery_state.py`, alleen lezen): `entry_state` geeft de staat van een regel uit haar pogingen. "Aangekomen" is een eindstand; een "gestart" zonder eigen afloop loopt een kwartier en geldt daarna als "onbekend". `rows_to_deliver` kiest wat er nog verstuurd moet worden uit de lijst en niet uit het oude statusveld: regels zonder poging, "mislukt" en "onbekend", en weigeringen alleen als de aanroeper het vraagt.
- **Eén poging** (`deliver_daily_revenue` in `orders/services/accounting_delivery.py`): onder het slot de regel vastleggen, de boeking opbouwen en "gestart" schrijven; buiten de transactie opzoeken; gevonden en gelijk is "aangekomen", gevonden en anders is "geweigerd" met de reden "andere inhoud"; niet gevonden is boeken, en na een weigering nog één keer opzoeken. De afloop en de oude velden op de dagomzet gaan in één transactie. Er start geen poging als het vastleggen faalt, de inrichting onvolledig is, de boeking wordt afgekeurd, er al een poging loopt, of een eerdere poging naar een andere administratie of een ander dagboek ging. Een regel met alleen nullen wordt niet verstuurd.
- **De oude velden** volgen de staat van de regel en worden bij elke stap 1 opnieuw gezet: geen poging of gestart is `pending`; mislukt, geweigerd en onbekend is `failed` met een regel in het synclogboek; aangekomen is `synced` met het kenmerk van het pakket; vóór de ingangsdatum of alleen nullen is `out_of_scope`. Getoetst met een nepstekker in `orders/tests_services_accounting_delivery.py`; er gaat in de tests niets naar een pakket.
- **Nooit opgeven**: dit pad roept `mark_sync_failed` niet aan. Een regel die niet aankomt blijft `failed` en wordt elke nacht opnieuw geprobeerd (weigeringen alleen met de knop of na het opslaan van de inrichting).

**Aangesloten.** `sync_daily_revenue` stuurt een aangemeld pakket door de deur (`sends_from_list`); de oude verzendtak staat voor dat pakket uit en een onverwachte fout in de deur laat niets als mislukt of geboekt tellen. Wie verstuurt wat:

| Plek | Wat | Weigeringen |
|---|---|---|
| Nachtrun van 22:30 (`generate_daily_revenue`) | de lijst kiest, na het vangnet; elke nacht, ook bij wekelijks of maandelijks; niet bij "alleen handmatig" | nee |
| Knop op Rapportage | genereren, vangnet, dan versturen binnen de gekozen periode (besluit eigenaar 23 nov 2026) | ja |
| Opslaan van de inrichting | vangnet, dan versturen; niet bij "alleen handmatig" (besluit eigenaar 23 nov 2026) | ja |
| Herkanscommando van 22:00 (`retry_accounting_syncs`) | geen dagomzet; anders zijn er twee nachtelijke verzenders | - |

### De randen van de deur (stap 10b)

- **De rem** (`brake_on` in `accounting_delivery_state.py`): staan er voor een administratie drie weigeringen door het pakket in het laatste uur, dan start er geen poging, ook niet met de knop. Een weigering van het opzoeken telt mee, "andere inhoud" niet. Na dat uur kan het weer. Zo blijft de sleutel onder de foutenlimiet van het pakket.
- **Het stopsein**: bij de rem, zodra het pakket de toegang weigert (niet ingelogd, geen recht), en zodra het pakket weigert wegens te veel aanroepen (`DeliveryNotSent(rate_limited=True)`, bij SnelStart een 429; besluit eigenaar 24 nov 2026), zegt de deur dat de run moet stoppen (`DeliveryResult.stop_run`). De poging telt als "niet verstuurd" en de volgende run probeert het opnieuw. `sync_daily_revenue` geeft dat door en de nachtrun, de knop en het inhalen na de inrichting stoppen hun lus; de rest wacht op de volgende run. Getoetst in `orders/tests_services_accounting_delivery_brake.py`.

- **Wisselen geweigerd**: zodra er voor de bakkerij een verzendpoging bestaat, ligt de plek vast. Een andere administratie kiezen of binden bij het koppelen (`_bind` in `orders/services/exact_connect.py`) en een ander dagboek voor de dagomzet opslaan op de inrichtkaart (`save_setup` in `exact_setup.py`) geven een fout met "neem contact op met MadeFlow"; de inrichting en de startdatum blijven dan staan. Ontkoppelen mag altijd, en opnieuw koppelen aan dezelfde administratie ook: na ontkoppelen geldt de administratie van de laatste poging. De toets staat in `administration_locked` en `journal_locked` (`accounting_delivery_state.py`), tests in `orders/tests_services_accounting_move.py`. De stekker van stap 11 moet als administratie de code van de Exact-administratie en als dagboek de code van het dagboek op de poging zetten; daar vergelijkt deze toets mee.

- **Met de hand verklaren** (`orders/services/accounting_delivery_declare.py`, commando `boeking_verklaren`; geen scherm): beheer verklaart één dagomzet of correctie, altijd met een naam. `--aangekomen --kenmerk X` schrijft een rij "aangekomen" (met de hand geboekt, of het staat al in de administratie); de dagomzet wordt `synced` met dat kenmerk en wordt niet meer verstuurd. `--opnieuw` schrijft een rij "mislukt": wat ervoor kwam telt niet meer, ook een "aangekomen" niet, en de volgende nachtrun probeert het opnieuw (eerst opzoeken, dus nooit dubbel). De rij krijgt de plek die nu is ingesteld (`list_place` in de afspraak per pakket); daardoor houdt een eerdere poging naar een andere administratie het versturen niet meer tegen. De toets "eerdere poging ging ergens anders heen" kijkt naar de laatste poging of verklaring van de bron (`source_place`). Voorbeeld: `python manage.py boeking_verklaren --tenant <slug> --dagomzet <id> --naam "<wie>" --aangekomen --kenmerk <kenmerk>`. `--opnieuw` wordt geweigerd voor een regel die na aankomst uit de nu ingestelde administratie is verwijderd (na een wissel van administratie dus niet) (teruglezen, keuze eigenaar 26 nov 2026): boekte de bakker hem zelf terug, dan vindt opzoeken op het eigen boekstuknummer die handboeking niet en zou MadeFlow dubbel boeken. `--aangekomen` op dezelfde plek wordt dan ook geweigerd ("staat al als aangekomen"). De uitweg ligt bij de bakker: hij of zijn boekhouder boekt hem met de hand terug en klikt op de kaart op Klopt zo. De administratie is van de klant; MadeFlow breit daar met beheeracties niets recht (keuze eigenaar 29 nov 2026, 1a, na de koude blik over 6j). Tests in `orders/tests_services_accounting_declare.py`.

- **Toch wisselen** (commando `boekhouding_administratie_wisselen --tenant <slug> --administratie <code> --naam "<wie>"`, `force_division` in `exact_connect.py`): voor als bij het koppelen de verkeerde administratie is gekozen. Bindt aan een administratie uit de opgehaalde lijst, wist de inrichting, laat de ingangsdatum staan en zet de startdatum daaraan gelijk. Het commando noemt de dagomzetten met een poging naar de oude administratie (`moved_sources`); daarvoor start geen poging tot beheer ze verklaart.

- **In de nachtelijke melding** (`delivery_lines` in `orders/services/accounting_list_report_delivery.py`, alleen voor een pakket dat vanaf de lijst verstuurt): per dagomzet wat niet is aangekomen met staat en reden ("geweigerd: ...", "mislukt: ...", "onbekend: ..."), wat nog niet is verstuurd met de reden (de inrichting is niet af, de rem staat erop, of nog geen poging), en regels waarvan de laatste poging naar een plek ging die niet meer is ingesteld. Staat de koppeling uit, dan is het één regel: "De koppeling staat uit; N regels wachten"; staat versturen op "alleen handmatig", dan "Versturen staat op handmatig; N regels wachten". Een regel met alleen nullen en een lopende poging worden niet gemeld. Tests per rij van de schakelaartabel in `orders/tests_services_accounting_list_report_delivery.py`.
- **Op het scherm**: bij zo'n pakket zegt de boekhoudtab onder de verstuurkeuze dat "Wekelijks" en "Maandelijks" alleen voor facturen gelden; de dagomzet gaat elke nacht, behalve bij "Uit".

## Btw

MadeFlow rekent de btw per bon en bewaart dat in de regel. Exact rekent zelf over het dagtotaal;
dat kan een cent schelen. Bij Exact is het pakket leidend.

## Controle

Elke nacht, na het maken van de dagomzet:

- krijgt elke dagomzet zonder regel er alsnog een, en wordt een regel van een verdwenen dagomzet
  ingetrokken;
- wordt per omzetdag en per btw-tarief het bedrag inclusief btw in de lijst naast de bestelregels
  gelegd;
- wordt geteld wat aan een dagomzet hangt maar er niet hoort (geannuleerd, terugbetaald, met
  factuur);
- gaat er één mail naar MadeFlow-beheer als er iets niet is aangekomen of niet klopt.

Draait de keten een nacht niet, dan meldt de controle van 23:20 dat.

## Stand

22 november 2026: deel 1 is gebouwd (de lijst schrijft mee; nog niet in productie). De natelling
bestaat ook als los commando dat alleen leest en de dagomzet-rijen naast de bestelregels legt;
dat is de versie voor een kopie van productie.

- Telregel: `orders/services/accounting_recount.py` (apart geschreven, zonder de optelcode van de
  dagomzet). Tests: `orders/tests_services_accounting_recount.py`.
- Commando: `python manage.py natelling_dagomzet --tenant <slug> --vanaf JJJJ-MM-DD --tot
  JJJJ-MM-DD`. Drukt per omzetdag en tarief alleen de verschillen af, plus de bestellingen die aan
  een dagomzet hangen maar er niet horen. Met `--ook-oude-rekenwijze` tellen ook de rijen van voor
  de huidige rekenwijze mee; die sluiten per ontwerp niet en zijn alleen ter informatie.

- De twee tabellen bestaan en zijn leeg: `AccountingEntry` (boekingsregel) en `AccountingDelivery`
  (verzendpoging) in `orders/models/accounting_entry.py`. Model en database weigeren wijzigen en
  verwijderen (trigger in `orders/migrations/0109_accounting_list.py`). De enige uitweg is
  `orders/services/accounting_entry_purge.py`, voor het verwijderen van een bakkerij en de
  demo-reset. Tests: `orders/tests_models_accounting_entry.py` en
  `orders/tests_services_accounting_entry_purge.py`.
- De boekhoudinstelling kent de ingangsdatum (`list_from`; leeg: de lijst doet niets) en de stempel
  van de nachtketen (`list_chain_ran_at`).
- De schrijfdeur: `record_entry` en `withdraw_entry` in `orders/services/accounting_entries.py`,
  met de veldenlijst (versie 1) en de vingerafdruk. De uitkomst is een resultaat, geen
  uitzondering; een lege of onleesbare verdeling en een betaalwijze buiten contant, pin, bitcoin
  en mollie geven een fout met reden. Eén uitzondering: "afrekenen bij afhalen" (`cod`), dat in
  oudere dagrijen zonder betaalde betaling nog als betaalwijze staat, wordt vastgelegd als
  online, zoals de boeking in het pakket hem al boekt (besluit eigenaar 24 november 2026). Tests: `orders/tests_services_accounting_entries.py`.

- Meeschrijven: `sync_daily_revenue` (`orders/services/accounting_sync.py`) legt de regel vast vlak
  vóór het versturen; een fout daarbij wordt gelogd en het versturen gaat door. Het vangnet
  `capture_entries` draait in de nachtrun (`generate_daily_revenue`) na de nakomers en vóór het
  versturen, ook als de koppeling uit staat. Tests: `orders/tests_services_accounting_capture.py`.
- In gebruik nemen: `python manage.py boekingenlijst_start --tenant <slug> --vanaf JJJJ-MM-DD` zet
  de ingangsdatum en weigert zodra er een regel bestaat. Zonder ingangsdatum doet de lijst niets.

- De natelling op de lijst: `recount_list` in `orders/services/accounting_recount.py` legt de
  geldende, niet ingetrokken regels naast de bestelregels, voor omzetdagen vanaf de ingangsdatum.
  Een dagomzet zonder regel komt zo als verschil boven. Eén cent per correctie op toegevoegde
  regels bij prijzen exclusief btw telt als verklaard. Tests:
  `orders/tests_services_accounting_recount_list.py`.

- De melding: na het versturen bouwt de nachtrun per bakkerij een rapport
  (`orders/services/accounting_list_report.py`) en stuurt één mail voor alle bakkerijen samen naar
  `PLATFORM_DIGEST_EMAIL`, alleen als er iets in staat. Daarna pas zet hij per bakkerij de stempel.
  Mislukt de mail, dan blijft de stempel oud en meldt `check_boeking_thuis` om 23:20 dat de keten
  niet is afgemaakt (stempel ouder dan drie uur). `generate_daily_revenue --dry-run` toont de
  tekst en verstuurt niets. Tests: `orders/tests_services_accounting_list_report.py`.

### Wat er in de mail staat en wat beheer ermee doet

De mail noemt ids, dagen en bedragen, nooit klantnamen of bestelnummers. Er wordt niets hersteld;
een punt komt elke nacht terug tot de oorzaak weg is.

| Regel in de mail | Betekenis | Wat te doen |
|---|---|---|
| Dagomzet N heeft geen regel (met reden) | vastleggen lukte niet, ook niet in het vangnet | de reden wegnemen; de volgende nacht komt de regel vanzelf |
| Dagomzet N is gewijzigd terwijl de bron vastligt | de rij veranderde na een verzendpoging; de oude regel blijft gelden | uitzoeken wat de rij wijzigde; het verschil met de hand corrigeren |
| Dagomzet N bestaat niet meer terwijl er een verzendpoging is | de rij is verdwenen, de boeking kan in het pakket staan | in het pakket kijken en met de hand tegenboeken |
| Dag en tarief: lijst X, bestelregels Y | lijst en bestellingen lopen uiteen | de bestellingen van die dag nalopen op een wijziging zonder correctie |
| Bestelling N hangt aan de dagomzet en hoort daar niet | geannuleerd, terugbetaald of met factuur, en toch in de dagomzet | de bestelling met de hand uit de dagomzet halen (min-correctie) |
| De natelling zelf is mislukt, of het vangnet zelf is mislukt | de controle crashte | het log lezen |

Bekende beperking: een bestelling zonder bevroren prijs inclusief btw (zakelijk, prijzen exclusief)
wordt nageteld met de prijscategorie die de klant nu heeft. Wisselt die categorie later van
exclusief naar inclusief, dan geeft zo'n bestelling op haar oude dag één cent verschil.

Volgorde hierna: Exact verstuurt de dagomzet vanaf de lijst.
Facturen, teruglezen en Moneybird volgen later.
