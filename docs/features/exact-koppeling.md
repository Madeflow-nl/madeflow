# Exact Online-koppeling

Status: gebouwd (30 nov 2026; plannen `docs/plans/archive/PLAN_EXACT_KOPPELING.md` en `docs/plans/PLAN_BOEKINGENLIJST.md`). Op `feature` en de testserver, nog niet op main. Voor een klant nodig: de goedgekeurde productie-app (`docs/runbooks/exact-productie-app.md`). De secties hieronder geven per onderdeel de stand en de proeven.

## Wat

MadeFlow boekt dagomzet en facturen in Exact Online en leest elke nacht terug of het er staat. Boekvorm (vastgesteld met een proef tegen een echte testadministratie, zie het plan):

- **Dagomzet**: één kasboeking per dag in het kasboek van de klant (sinds PLAN_EXACT_KASBOEK, 7 dec 2026). Contant blijft in de kas, pin, online en cadeaubon gaan als regel naar hun eigen rekening, en de omzet staat er per tarief inclusief btw met een inclusief-code.
- **Facturen**: verkoopboeking op de klant.
- **Verwerken** blijft een handeling in Exact; pas daarna telt een boeking mee in de btw.

## Clientlaag

`orders/services/providers/exact_client.py` is de enige plek die Exact aanroept. De regels komen uit de proef en uit de documentatie van Exact:

| Situatie | Gedrag |
|---|---|
| 429 (60 per minuut per administratie) | Geen `Retry-After`. Wacht tot `X-RateLimit-Minutely-Reset`, één herkansing, daarna `ExactRateLimited`. Daglimiet op: direct stoppen. |
| 4xx | `ExactRejected`, nooit herkansen. Tien fouten per uur per endpoint blokkeert de sleutel. |
| 500 met tekst | Invoerfout van Exact ("Verplicht: Dagboek"). `ExactRejected` met die tekst, als platte tekst en afgekapt op 300 tekens. |
| 5xx zonder tekst, time-out, netwerk | `ExactUnavailable`: later opnieuw, en dan eerst opzoeken of de boeking er al staat. |
| 04:00 tot 04:30 | Onderhoud bij Exact: geen aanroep, `ExactUnavailable`. |
| Lijsten | `d` is een lijst (met `$top`) of een object met `results`; `get_rows` volgt `__next` over alle pagina's (60 per pagina) en weigert een vervolglink naar een andere administratie. |
| Lege lijst | Kan ook "geen leesrecht" betekenen. `get_rows_or_no_access` vraagt een proef-aanroep waarvan de uitkomst bekend is. |
| Aanmaken | Alleen het id in de respons is betrouwbaar; een respons zonder id is een fout. |

`rate_state(division)` geeft de laatst bekende stand van de limieten per administratie (uit de cache), voor taken die veel aanroepen doen.

## Koude blik 21 november 2026

Een onafhankelijke review vond vier fouten die boeken blokkeerden of stil boekingen wegliet. Hersteld, elk met een test die het echte geval nabootst:

1. Een creditnota kreeg het boekstuknummer van een factuur (eigen teller in MadeFlow) en werd bij de weigering van Exact als "staat er al" gelezen. Nu een eigen reeks en overnemen alleen bij dezelfde referentie.
2. De koppelflow vulde de rekeningen zonder type en met één pagina, waarna de inrichtkaart crashte. Nu via de inrichting (alle pagina's, met type), en de kaart leest een oudere lijst zonder type zonder te crashen.
3. Een dag met "afrekenen bij afhalen" was niet te boeken. Zie hierboven.
4. Een factuur die verstuurd werd terwijl de inrichting onvolledig was, bleef op "overgeslagen" staan en kwam nooit meer mee. Nu wacht hij op "te boeken" en wordt hij na het opslaan van de inrichting en elke nacht alsnog aangeboden (`orders/services/accounting_catch_up.py`).

De overige bevindingen (zeven middel, drie laag) staan in het plan.

## Tokens

`orders/services/exact_token_chain.py`, model `ExactTokenChain`. De tokenketen hoort bij de app plus de Exact-gebruiker, niet bij de zaak: Exact houdt per gebruiker één refresh-token geldig, en een tweede autorisatie maakt de eerste ongeldig. Koppelt één gebruiker (bijvoorbeeld een boekhouder) meerdere zaken, dan delen hun koppelingen dezelfde keten.

- Toegangstoken 600 seconden; verversen vanaf 570 seconden. Eerder geeft Exact HTTP 400 "access_token not expired"; dat is geen verbroken koppeling en wordt niet zo gemeld.
- Verversen gebeurt onder een rij-slot per keten; het nieuwe paar wordt opgeslagen vóór het gebruikt wordt.
- Een geweigerde of ontbrekende refresh-token zet "koppel opnieuw" op de koppeling. Een netwerkfout laat het oude paar staan.
- Verversen en opslaan van het nieuwe paar lopen over een eigen databaseverbinding `tokens` (zelfde database, `settings.base.with_token_alias`) in een eigen transactie. Rolt een lopende transactie terug (bijvoorbeeld de betaalwebhook bij "per factuur boeken"), dan blijft het nieuwe paar staan; Exact heeft het oude dan al ingetrokken (bevinding 9 van de koude blik, 26 nov 2026). In tests ververst het over `default` (`EXACT_TOKENS_ON_DEFAULT`); `EchteTransactieTests` toetst het losse committen met echte transacties, met een tegenproef.
- Tokens staan Fernet-versleuteld in `ExactTokenChain.tokens`, niet meer in `AccountingConfig.credentials`.
- Ontkoppelen maakt de koppeling los van de keten; de laatste gebruiker wist de tokens.
- De refresh-token is 30 dagen geldig. Een zaak die een maand dicht is zou daardoor opnieuw moeten koppelen. Daarom doet de nachtrun van de dagomzet (`generate_daily_revenue`) voor elke gekoppelde tokenketen één lichte leesvraag (`exact_token_chain.keep_alive`): die ververst het paar en toont of de toegang er nog is. Eén aanroep per keten, ook als meer zaken hem delen. Mislukt hij, dan staat dat in de nachtelijke melding van de boekingenlijst aan beheer.

## Dagomzet

`orders/services/providers/exact_daily_revenue.py`. Exact verstuurt de dagomzet uitsluitend vanaf de boekingenlijst, door de verzenddeur (ADR-0021 regel 4; stap 11 van `docs/plans/PLAN_BOEKINGENLIJST.md`, 24 november 2026). De stekker bouwt de boeking uit de boekingsregel, niet uit de dagomzet-rij. Eén kasboeking (`financialtransaction/CashEntries`) per regel, in het kasboek van de inrichtkaart (sinds 7 dec 2026, PLAN_EXACT_KASBOEK; daarvoor een memoriaal in een eigen MadeFlow-dagboek). In een kasboeking is een positief bedrag geld de kas in en een negatief bedrag geld de kas uit; de kas zelf is de rekening van het kasboek en krijgt geen regel. De oude vorm (bedrag exclusief met ons eigen btw-bedrag) is vervallen; buiten de lijst om boeken weigert de stekker.

| Regel | Rekening | Bedrag |
|---|---|---|
| Contant (uit elke kassalade) | Geen regel: het blijft op de kasrekening van het kasboek | |
| Per andere boekgroep (de kas uit) | De rekening uit de inrichting: pin, online, bitcoin, cadeaubon, en pin via de eigen pinterminal (CCV of Pin Vandaag, groep `ccv`) | Min wat er in die boekgroep is betaald |
| Per btw-tarief (de kas in) | De omzetrekening van dat tarief, met de btw-code die inclusief rekent | Het bedrag inclusief btw; geen eigen btw-bedrag, Exact rekent de btw uit |
| Fooi op 0% (de kas in) | De fooi-rekening uit de inrichting, met of zonder btw-code zoals daar gekozen | Het bedrag van de fooi-rubriek op 0% |
| Verkochte cadeaubon (de kas in) | De cadeaubonrekening uit de inrichting, met btw-code 0 "geen btw" (meervoudige bon, de boekhouder 7 dec 2026); zonder code 0 in de lijsten zonder btw-code | Het bedrag van de verkochte bonnen |

Het saldo van de kasboeking is daardoor precies het contante geld van die dag. Begin- en eindsaldo stuurt MadeFlow niet mee: Exact rijgt ze zelf aan elkaar, ook met handboekingen van de boekhouder ertussen (proef 7 dec 2026).

- **Inclusief.** De boeking sluit altijd op de bedragen inclusief, omdat Exact de btw uit het bedrag inclusief haalt. Over een maand kan de btw in Exact enkele centen afwijken van wat MadeFlow per bon berekende (bij Moneybird, dat ook uit inclusief rekent: zes cent op een maand).
- **Fooi.** Alleen het 0%-bedrag van de fooi-rubriek gaat naar de fooi-rekening. Staat er in die rubriek iets op een ander tarief, dan volgt dat de rij van dat tarief.
- **Geen standaardrekening.** Een boekgroep of tarief zonder keuze in de inrichting geeft geen boeking; de reden staat bij de regel.
- **Sluit de regel niet** (betaald is niet gelijk aan omzet inclusief), dan wordt er niets opgebouwd.
- **Ruil zonder geld** en **correcties** (negatieve bedragen, eigen boekdatum) gaan in dezelfde vorm.
- **Cadeaubon (sinds COMMIT_22, 30 nov 2026).** Een verkochte bon is tegoed, geen omzet: een regel op 0% in de rubriek `tegoedbon` gaat de kas in (in het memoriaal: credit) naar de rekening van de rol "Cadeaubonnen (nog te leveren tegoed)" (bij een ijssalon 23140), zonder btw-code. Betalen met een bon is de betaalwijze `cadeaubon` en gaat de kas uit op dezelfde rekening. Een bonverkoop met btw wordt geweigerd (tegoed heeft geen btw tot het wordt ingewisseld). De inrichtkaart vraagt de rekening zodra er een productcategorie of kassaknop met rubriek `tegoedbon` is; zonder rekening wordt de dag niet opgebouwd. Gedeeltelijk inwisselen werkt omdat de dagomzet sinds COMMIT_22a per betaling verdeelt. De kassakant (bon verkopen, saldo, inwisselen) is een eigen plan (`PLAN_KASSA_CADEAUBON.md`). Knipkaarten blijven omzet bij verkoop (9%). Moneybird kent de groep nog niet (backlog, ombouw naar de boekafspraak).
- **Pin via de eigen pinterminal (sinds COMMIT_21, 30 nov 2026).** Een pin via de CCV- of Pin Vandaag-terminal is een eigen boekgroep `ccv` en landt op de rekening van de rol "Pin via de eigen pinterminal"; die rol vraagt de inrichtkaart zodra de bakkerij een CCV- of Pin Vandaag-sleutel heeft. De groep volgt de aanbieder van de betaling (`pos_provider`), niet het betaalveld: een pin op de Mollie-terminal blijft online. Zo'n verkoop telt in de dagomzet op de dag van afronden, zoals contant en pin; daarvoor viel hij helemaal buiten de dagomzet. Zonder rekening voor `ccv` wordt de dag niet opgebouwd ("geen rekening ingesteld voor betaalwijze 'ccv'"). Moneybird boekt deze groep nog op Tussenrekening Mollie (1300); dat lost de ombouw van Moneybird naar de boekafspraak op (vault-backlog, 30 nov 2026).
- **Boekstuknummer en kenmerk.** Exact kiest het boekstuknummer. Een eigen nummer schuift de nummering van de boekhouder op, en zijn volgende handboeking botst dan met de onze (proef 7 dec 2026). Elke regel draagt in de omschrijving het kenmerk `[MF <id van de dagomzet>]`, afgesloten met `]` zodat `[MF 12]` nooit `[MF 123]` vindt. De boekhouder boekt in hetzelfde kasboek ook zelf (kasuitgaven).
- **Afrekenen bij afhalen** is een besteloptie, geen betaalmiddel; in de boekingsregel staat alleen de boekgroep waar het geld binnenkwam.
- **Contant** blijft in het kasboek. Een regel op de kasrekening zelf weigert de stekker (de kas zou dan dubbel tellen). Er is één kasboek voor alle kassalades (keuze 7 dec 2026); een eigen kasboek per lade komt pas als een klant erom vraagt. Contant betaalde kosten boekt de boekhouder **niet** in het kasboek (keuze 3a, 7 dec 2026): de volgende telling ziet ze als tekort en boekt dat op kasverschillen; de boekhouder boekt het met een memoriaal over naar de kostenrekening. In het kasboek erbij zou de uitgave twee keer van de kas gaan. Werkwijze voor de boekhouder: `docs/runbooks/exact-kasboek-overstap.md`.
- **Verwerken.** De boeking staat in Exact op "te verwerken" tot iemand hem verwerkt (Financieel, Boekingen, Verwerken). Pas daarna telt hij mee in de btw-aangifte.
- **Alleen de eigen bakkerij.** Een regel van een andere bakkerij wordt met deze koppeling niet opgebouwd; een dagboekcode met andere tekens dan letters en cijfers ook niet.

Het bestand rondt niets af (`pricing/tests_vat_borging.py` bewaakt dat): de bedragen komen uit de boekingsregel.

**Opzoeken en vergelijken.** Vóór elke boeking zoekt de verzenddeur of hij er al staat:

- **Op kenmerk.** `CashEntryLines` met `substringof('[MF <id>]',Description)`. Vindt het kenmerk regels van meer dan één boeking, of een boeking in een ander dagboek, dan neemt MadeFlow niets over en zegt dat; de bakker kijkt met de hand. (Tot 7 dec 2026: op nummer, dagboek en boekjaar in het memoriaal.)
- **Leeg is pas "staat er niet" met bewijs van leesrecht.** Exact geeft zonder leesrecht ook een lege lijst. Bewijs: er staat een kasboeking in de administratie, of (in een nieuwe administratie) het eigen dagboek is te lezen. Blijft alles leeg, dan telt dat als "geen toegang" en stopt de run voor deze administratie. Het bewijs geldt een kwartier. Exact weigert een dubbele kasboeking niet: het opzoeken vooraf en de lopende poging (een tweede run wacht) zijn de rem.
- **Vergelijken** gaat op de boekdatum en, per rekening en btw-code, het bedrag. Exact geeft een kasboekregel met een inclusief-code terug als bedrag exclusief (`AmountFC`) met het btw-bedrag ernaast (`AmountVATFC`); inclusief is de som (proef 7 dec 2026). Staat er onder het kenmerk iets anders, dan is dat "andere inhoud" en wordt er niets overgenomen.

**Boeken: drie soorten fouten.** De stekker zegt bij elke fout of er iets verstuurd kan zijn:

| Wat er gebeurde | Afloop van de poging |
|---|---|
| Exact antwoordt en weigert (4xx, of 500 met tekst) | geweigerd; bij 401 of 403 "geen toegang", en dan stopt de run |
| Onderhoud, geen verbinding gekregen, de limiet, de token | mislukt: aantoonbaar niet verstuurd |
| Time-out na verzenden, verbroken verbinding, lege serverfout, een geslaagd antwoord zonder leesbaar id | onbekend: de volgende poging zoekt eerst op |

**In de nachtelijke melding.** Een regel waarvoor geen boeking is op te bouwen (geen rekening voor een boekgroep, een tarief zonder rij, de regel sluit niet) staat in de mail aan beheer als "nog niet verstuurd: de boeking is afgekeurd", met de reden van de stekker.

**Storingstests** (`orders/tests_services_exact_list_storing.py`): de echte stekker door de verzenddeur, tegen een nagespeeld kasboek dat, zoals Exact, een dubbele boeking niet weigert. Getoetst: geen antwoord na verzenden (wel en niet aangekomen), uitval tussen verzenden en vastleggen, twee runs tegelijk (de tweede wacht), een toch dubbel geboekte dag (niets overnemen, niet nog eens boeken), een trage poging na aankomst, een verlopen token, een wijziging van de dagomzet tijdens het versturen, en geweigerde toegang. In elk geval staat er hooguit één boeking in Exact.


## Facturen en creditnota's

`orders/services/providers/exact_invoices.py`. Een factuur is een verkoopboeking (`salesentry/SalesEntries`) in het verkoopboek uit de inrichting, op de klant.

**Aan sinds 30 november 2026** (proef met de factuurvorm op de testadministratie). Per btw-tarief één regel met de inclusief-code uit de inrichting, het bedrag **inclusief** btw (`AmountFC`) en ons eigen btw-bedrag (`VATAmountFC`). Factuur 3 x 3,95 incl. 9% (btw per regel 0,99): Exact boekt debiteur 11,85, btw 0,99, omzet 10,86, precies de factuur. Getoetst naast drie andere vormen: zonder ons btw-bedrag rekent Exact zelf (0,98, een cent naast de factuur); het oude bedrag exclusief met een inclusief-code zette de debiteur op 10,86 (fout). Een factuur met 9% en 21% en een creditnota (negatief, `Type` 21) gaven in dezelfde vorm precies de factuur. De proefboekingen zijn daarna verwijderd.

- **Regels**: per btw-tarief één regel met de omzetrekening en de inclusief-code van dat tarief, het bedrag inclusief btw en ons eigen btw-bedrag (`VATAmountFC`).
- **Nummer**: het boekstuknummer is afgeleid van het factuurnummer: jaar (twee cijfers) plus volgnummer (zes cijfers), dus `MF-2027-0412` wordt `27000412`. Creditnota's hebben in MadeFlow een eigen teller (`CN-2027-0001` bestaat naast `MF-2027-0001`); zij krijgen de bovenste helft van de reeks, dus `CN-2027-0001` wordt `27500001`. Bij een herkansing neemt MadeFlow een bestaande boeking alleen over als ook de referentie (`YourRef`) gelijk is; staat er onder dat nummer iets anders, dan gaat de weigering van Exact door naar de bakker. Exact staat alleen gehele getallen van hooguit acht cijfers toe. Het volledige factuurnummer staat in `YourRef` en in de omschrijving. Exact weigert een tweede boeking met hetzelfde nummer in hetzelfde dagboek; bij een herkansing zoekt MadeFlow de bestaande boeking op en neemt dat id over.
- **Klant**: gezocht op e-mail (hoofdletterongevoelig). Zonder e-mail op naam, en alleen bij precies één klant met die naam; anders een nieuwe klant. Een mislukte zoekvraag is een fout en maakt geen nieuwe klant aan. Een lege uitkomst telt pas als "bestaat niet" wanneer een proef-aanroep met bekende uitkomst wel rijen geeft: Exact geeft bij ontbrekend leesrecht ook een lege lijst. Vreemde tekens in naam of e-mail (apostrof, ampersand) blijven één zoekterm.
- **Volgorde**: eerst de boeking opbouwen, dan pas de klant zoeken of aanmaken. Ontbreekt er iets in de inrichting, dan is er nog niets in Exact gebeurd.
- **Creditnota**: `Type` 21 met negatieve regels. Exact heeft geen veld dat hem aan het origineel koppelt; het nummer van het origineel staat in de omschrijving. Staat het origineel niet in Exact (of in een ander pakket, zie `boekhoudpakket-wisselen.md`), dan wordt de creditnota niet geboekt.
- **Factuur-pdf (COMMIT_11)**: na een geslaagde boeking hangt `exact_documents.py` de pdf die de klant kreeg als document aan de boeking: `documents/Documents` met `Type` 10 (verkoopfactuur), de klant en `FinancialTransactionEntryID` = het `EntryID`, dan `documents/DocumentAttachments` met de pdf. Een herkansing zoekt eerst een document van type 10 bij die boeking en maakt geen tweede. Mislukt het document, dan blijft de boeking geslaagd (geen `failed` op de factuur) en komt er een regel `accounting_pdf_not_sent` in het activiteitenlog van de factuur ("pdf niet meegestuurd" met de reden). Niet mee: een factuur zonder pdf, een lege pdf en een pdf boven 10 MB. Mislukt de bijlage, dan gaat het lege document weer weg. De pdf wordt alleen gezocht binnen de bakkerij van de koppeling. Proef 30 nov 2026 op de testadministratie: zo'n document is via de filter op `FinancialTransactionEntryID` terug te vinden; het veld `Document` op de verkoopboeking blijft leeg.
- **Voor de boekhouder**: het verkoopboek kan gedeeld worden met handmatige facturen zolang die een andere nummerreeks gebruiken dan jaar-plus-volgnummer van MadeFlow. De bankmatching van Exact herkent het boekstuknummer, niet het factuurnummer met voorvoegsel; dit komt in de inrichtlijst.

Getoetst tegen een echte testadministratie (21 nov 2026): klant met apostrof en ampersand twee keer gezocht geeft dezelfde klant, dezelfde factuur twee keer aangeboden geeft één boeking, de creditnota komt als "Creditfactuur verkoop" met ons eigen btw-bedrag.

## Betalingen van facturen (COMMIT_12)

`orders/services/invoice_receipts.py` en `orders/services/providers/exact_payments.py`. Een factuur die via MadeFlow betaald is (betaallink, betaalde webshopbestelling, incasso of bitcoin) krijgt in Exact een ontvangst; een storno een tegenboeking; een terugbetaling van een creditnota via Mollie een ontvangst met min (keuze eigenaar 30 nov 2026, 1a 2a). Een betaling per bank boekt MadeFlow niet: die boekt de boekhouder.

- **Eén regel per geldgebeurtenis** (`InvoiceReceipt`): betaling, storno of terugbetaling, met het kenmerk bij de betaalaanbieder (`tr_`, BTCPay-id, `re_`), het bedrag met teken, de dag en het pakket. Het kenmerk is uniek per soort, dus een dubbele webhook legt niets dubbel vast. Bedrag, soort en kenmerk veranderen nooit; alleen het resultaat van het boeken komt erbij. Een storno legt alleen een tegenregel vast als de betaling al was vastgelegd; anders is er niets te boeken. Staat een factuur op betaald met een kenmerk dat al gestorneerd is, dan is de betaling niet eenduidig en boekt MadeFlow niets (fout naar de bakker, zelf boeken).
- **Boekvorm** (sinds PLAN_EXACT_KASBOEK, keuze 7 dec 2026 1a): een kasboeking in het kasboek van de dagomzet. Een regel Debiteuren met de klant van de verkoopboeking en `OurRef` = het boekstuknummer van die verkoopboeking, het bedrag de kas in. Niet contant betaald? Dan gaat hetzelfde bedrag met een tweede regel de kas weer uit naar de rekening van de betaalwijze (online: de tussenrekening van de betaalaanbieder), zodat de kas gelijk blijft. Contant op een factuur (ook uit een andere kassalade) komt echt in de kas. Zo krijgt de ontvangst in Exact het factuurnummer mee. Afletteren doet de boekhouder; dat kan niet via de API. Proef 7 dec 2026 in kasboek 10 van Proefadministratie: debiteurregel met `Account` en `OurRef` aanvaard (26770004). Tot 7 dec 2026 was dit een memoriaal in het MadeFlow-dagboek.
- **Kenmerk**: `[MFO <nummer van de ontvangst>]` achteraan in de omschrijving (het nummer is `90.000.000` plus het id van de regel). De omschrijving wordt ingekort tot 60 tekens, maar het kenmerk nooit. Exact kiest het boekstuknummer. De eindtoets per maand telt alleen regels met het kenmerk van een dagomzet: ontvangsten staan niet op de boekingenlijst en zijn geen omzet.
- **Herkansing**: eerst zoeken op het kenmerk. Een gevonden boeking in het kasboek wordt overgenomen. Staat het kenmerk in meer dan één boeking of in een ander dagboek, dan boekt MadeFlow niets en meldt het. Exact weigert een dubbele kasboeking niet, dus dit opzoeken is de rem.
- **Rekening Debiteuren**: de enige rekening van type 20 in de rekeningenlijst van de koppeling. Geen of meer dan één: fout, niets geboekt.
- **Wanneer**: elke betaald-trigger zet de factuur op "te registreren" (`flag_payment_pending`, voor elk pakket dat `invoice_payments` kan); het command `sync_accounting_payments` (kwartier) legt de ontvangsten vast en boekt ze, een mislukte poging gaat via de bestaande melding en herkansing (`accounting_sync`). Een storno legt de tegenregel vast in `reopen_invoice_after_chargeback`. In het logboek van de factuur: "invoice_receipt_booked" per geboekte ontvangst.
- **Teruglezen**: in de nachtketen leest `exact_receipt_readback.py` (via `read_back`) een geboekte ontvangst als hij nog nooit gelezen is, als een regel veranderde of verwijderd is. Verwijderd of een ander bedrag: een melding aan de bakker (soort `exact_receipt_changed`), één keer per verandering; MadeFlow boekt hem nooit opnieuw. Een lege uitkomst telt pas als verwijderd met een vers leesbewijs. Alleen ontvangsten uit de administratie van de koppeling.
- **Werkelijk bedrag**: de ontvangst is wat er betaald is (betaling of betaallink), het factuurtotaal alleen als dat onbekend is. Na een storno kiest MadeFlow de volgende betaling die nog niet gestorneerd is, ook de betaallink.
- **Wacht op de factuur**: zolang de factuur zelf niet in Exact staat (en facturen staan voor Exact nog uit, zie hierboven) wacht de ontvangst. Een factuur uit een ander pakket of op "zelf boeken" krijgt geen ontvangst.

**Bewezen op de feature-server, 30 nov 2026** (proefbakkerij `exactproef-feature`, administratie Proefadministratie, na het aanzetten van facturen): factuur EXAF-2026-0001 van bestelling EXA-2026-0002 (16,35, btw 1,35) staat in verkoopboek 70 als nr 26000001: debiteur 16,35, btw 1,35, omzet 15,00. Een incassobetaling (`tr_`-kenmerk, via `confirm_invoice_paid_from_mandate`; Mollie heeft op de proefbakkerij geen sleutel) gaf via het command `sync_accounting_payments` één ontvangst in dagboek 92, nr 90000001: debet de rekening voor online betalingen, credit Debiteuren 16,35 op dezelfde klant. Een storno (`reopen_invoice_after_chargeback`) gaf nr 90000002 met omgekeerd teken; de factuur staat in MadeFlow weer open. Een tweede run: 0 verwerkt. Het teruglezen las beide ontvangsten als "ok". De eindtoets van november slaat ze over; zijn verschillen zijn die van scenario 5 (met de hand gewijzigd en verwijderd) plus de correctie van 16 november die de nachtrun nog stuurt (de bestelling ging op factuur). Let op: op de proefbakkerij staat "online betalingen" op 1290; bij een echte klant hoort daar de tussenrekening van de betaalaanbieder (hulpje op de kaart, COMMIT_18).

## Betaald per bank (COMMIT_15)

`orders/services/accounting_paid_sync.py` (`mark_paid_from_accounting`), `orders/services/providers/exact_paid.py` en het command `sync_accounting_paid` (elke dag 08:30, voor de herinneringen van 09:00 en buiten het onderhoudsvenster 04:00-04:30). Een factuur die de klant per bank betaalt en die de boekhouder (of de bankkoppeling van Exact) aflettert, staat de volgende ochtend in MadeFlow op betaald; er gaat geen herinnering meer uit.

- **Wie**: verstuurde, onbetaalde facturen (geen creditnota, zonder creditnota ertegenover) die in dit pakket staan (`accounting_provider` en `accounting_external_id`). Een factuur met een creditnota volgt de creditlogica en wordt hier niet betaald genoemd.
- **Wanneer betaald**: in `cashflow/Receivables` heeft elke post een eigen `EntryID`; het id van onze verkoopboeking staat in `TransactionEntryID`. Betaald is: minstens één post met ons boeking-id en geen daarvan nog open (`IsFullyPaid`). Bij een deelbetaling splitst Exact de post (oude rij betaald, nieuwe rij voor de rest, beide met hetzelfde `TransactionEntryID`), dus de factuur blijft open. Een lege lijst bewijst niets (geen leesrecht geeft ook een lege lijst). **Correctie 30 nov 2026:** spike-toets A las het `EntryID` van de post als boeking-id; de ketenproef op de testserver (factuur EXAF-2026-0002, afgeletterd in de testadministratie) vond daardoor niets. Hersteld en tegen het echte Exact nagekeken.
- **Aanroepen**: per twintig facturen twee leesaanroepen (eigen rijen, dan alle rijen onder die boekstuknummers), niet één per factuur. Zonder kandidaten geen aanroep.
- **Wat er gebeurt**: `is_paid` en `paid_at`, een regel `invoice_paid_from_accounting` in het activiteitenlog met de bron ("Exact Online"). Geen ontvangst terug naar Exact (`accounting_payment_status` blijft staan): het geld staat daar al.
- **Nooit**: terugzetten naar onbetaald. Gaat een post later in Exact weer open, dan wijzigt MadeFlow niets (een melding daarvoor staat nog open, zie het plan). Een fout van Exact bij een bakkerij laat die bakkerij ongemoeid; de volgende ochtend opnieuw.
- **Nog te bewijzen in de proefmaand (feature-server)**: een factuur per bank betaald en afgeletterd in Proefadministratie staat de ochtend erna op betaald; een deelbetaling niet; de herinnering van 09:00 slaat hem over.

## Webhook (COMMIT_16a: luisterpost)

`orders/views/exact_webhook.py` en `orders/services/providers/exact_webhooks.py`, route `/webhooks/exact/` op het platformadres. Een melding is een aanleiding, geen bron van waarheid: wat betaald is leest MadeFlow altijd zelf bij Exact.

- **Geheim**: `EXACT_WEBHOOK_SECRET` (het webhook-geheim van de app uit het App Center). Leeg: de route geeft 404 en Exact kan niet abonneren (fail-closed).
- **Abonneren**: Exact POST't bij het abonneren eerst naar het adres en weigert bij iets anders dan 200 ("Post to callback URL endpoint returns 404"). Abonneren kan alleen op boekingssoorten (`SalesEntries`, `GeneralJournalEntries`, `BankEntries`, `CashEntries`, `PurchaseEntries`); `FinancialTransactions` wordt geweigerd (30 nov 2026, Proefadministratie).
- **Handtekening**: `HashCode` is HMAC-SHA256 over de ruwe `Content`-node met het geheim. Fout of afwezig: 401. Body boven 64 kB: 413 vóór het parsen.
- **Nu**: een geldige melding geeft 200 en een logregel `exact_webhook_received` met soort, actie en administratie, nooit de inhoud. Er gebeurt verder niets.
- **Toets B (volgende stap)**: op de feature-server, met het geheim gezet, Proefadministratie abonneren op `SalesEntries` en `GeneralJournalEntries`, een factuur afletteren en in het log kijken of er een melding kwam. Komt er een: 16b laat de melding `mark_paid_from_accounting` voor die administratie inplannen. Komt er geen: de nachtrun van 08:30 blijft het enige pad.

## Productie-app (COMMIT_23)

Zonder goedgekeurde productie-app kan MadeFlow geen administratie van een klant koppelen. Rechten per onderdeel (in één keer, ook voor de pdf en de webhook), formulierteksten en de stappen na indienen: `docs/runbooks/exact-productie-app.md`. De productowner dient in via het App Center.


**Rechten per aanroep (1 dec 2026):** `orders/services/providers/exact_scopes.py` zet per Exact-resource de scope en de methodes, en `REQUESTED` wat in het App Center is ingediend. `orders/tests_exact_scopes.py` zoekt de bestanden die Exact aanroepen op inhoud (niet op naam), en faalt bij een resource zonder regel, een schrijvende aanroep met een methode die niet in de tabel staat, of een aanvraag die afwijkt van wat de aanroepen nodig hebben. Tegenproef: zonder regel voor `crm/Accounts`, en met Beheren op administration, faalt hij. Sinds 1 dec 2026 staat ook `users/UserHasRights` erin (rechtencontrole van de boekhoudwizard, `exact_rights.py`); de detailpagina was die dag niet te lezen (storing Exact), echte aanroep met de productie-app op customers (exactproef) gaf HTTP 200 met `{"d": {"UserHasRights": true}}`, dus binnen de ingediende rechten. Ook `financial/FinancialPeriods` (GET, Financial accounting) voor de boekjaarcheck van de wizard; echt aangeroepen op 1 dec 2026 (productie-app, exactproef): filter `StartDate le datetime'..' and EndDate ge datetime'..'` geeft voor 2026-12-01 en 2027-01-01 één periode, voor 2030-01-01 een lege lijst.
**Kasboek (7 dec 2026, PLAN_EXACT_KASBOEK):** `financialtransaction/CashEntries` (GET, POST) en `CashEntryLines` (GET) vallen onder Financial accounting, dat al op Beheren is aangevraagd: er is geen nieuwe beoordeling nodig. De gebruiker van de koppeling heeft daarnaast het vinkje "Kasboekingen invoeren, bewerken en verwijderen" (tabblad Financieel) nodig. Zonder dat vinkje geeft Exact 403 en `UserHasRights` False (proef op test, Proefadministratie kasboek 10). De rechtencontrole en de inloghulp noemen het.
## Koppelen en administratie kiezen

`orders/services/exact_connect.py`, view `accounting_exact_choose_division`, scherm `templates/settings/_tab_boekhouding_exact.html`.

- Na het inloggen bij Exact haalt MadeFlow de gebruiker en de administraties op. Is er één administratie, dan is die gekozen. Zijn er meer (bijvoorbeeld bij een boekhouder), dan blijft de koppeling uit tot de eigenaar op de boekhoudtab een administratie kiest. `CurrentDivision` van Exact is geen keuze: dat is de administratie waarin de gebruiker toevallig het laatst werkte.
- Alleen een administratie uit de opgehaalde lijst wordt geaccepteerd; de keuze komt in het logboek.
- Nooit half gekoppeld: mislukt het ophalen van gebruiker, administraties of rekeningen, dan staat de koppeling uit en volgt een melding.
- **Koppelen in stukken** (V6c, 3 dec 2026): `exchange_exact_code` en `connect_exact` in `orders/views/accounting_oauth.py` doen het inwisselen en verbinden, zodat de eigenaar en de boekhouder hetzelfde pad volgen. Een state van een boekhouder (`guest`) wordt na de terugkeer apart geparkeerd en naar de boekhouderpagina doorgestuurd, nooit naar de gewone afronding.
- **Slot tot de eigenaar bevestigt** (V6a, 3 dec 2026): staat `AccountingConfig.approval_pending` aan, dan meldt `setup_missing` (en die van de kastelling) dat de eigenaar nog moet bevestigen, zodat alles wacht zoals bij een inrichting die nog niet af is, en weigert `exact_client` elke POST, PUT en DELETE. Lezen mag, zodat de boekhouder rekeningen kan kiezen. Standaard uit; ontkoppelen zet het uit, en de eigen koppeling van de eigenaar ook.
- Opnieuw koppelen met dezelfde administratie behoudt de inrichting. Een andere administratie kiezen wist hem, want de rekeningen zijn anders. Sinds 1 dec 2026 klopt dit ook na ontkoppelen: ontkoppelen laat bij Exact de gebonden administratie en de keuzes van de kaart staan (`KEPT_ON_DISCONNECT` in `orders/services/accounting_disconnect.py`), tokens en startdatum gaan weg. Daarvoor wiste ontkoppelen alles (gevonden 29 nov en 1 dec; test `orders/tests_services_accounting_disconnect_inrichting.py`).
- De vaste rollen (tussenrekening, btw) worden bij Exact niet automatisch op rekeningnummer gekoppeld: in het standaardschema van Exact is 1300 Debiteuren en 1600 Crediteuren.

## Afspraak per pakket

Exact Online is het eerste pakket dat de afspraak uit ADR-0022 invult (`orders/services/providers/contract.py`, register in `registry.py`, invulling in `exact_provider.py`). De gedeelde sync (`accounting_sync.py`) kiest voor Exact via het register en niet meer met een eigen tak. Wat Exact nog niet kan staat uit in `Capabilities` en weigert met "wordt nog niet ondersteund". Moneybird en SnelStart lopen nog via hun eigen takken; het aantal takken is bevroren in `tests/test_provider_branches.py`.

De werkwijze voor de kas (contant in het kasboek, pin en online naar een tussenrekening, afdracht naar een tussenrekening voor de bank, geen contante kosten in MadeFlow) staat als regel 7 in ADR-0022 (7 dec 2026). De overstap van een klant staat in `docs/runbooks/exact-kasboek-overstap.md`.

## Proef: een echte maand door de dagomzetcode (23 november 2026)

De dagomzet van oktober 2026 van een echte bakkerij (alleen de dagrijen: bedragen per btw-tarief en per betaalwijze, geen namen of bestelnummers) is met `exact_daily_revenue` geboekt in de testadministratie, in het proefdagboek met btw. Dit was de bestaande boekvorm: exclusief-codes met ons eigen btw-bedrag.

| Toets | Uitkomst |
|---|---|
| Aangenomen | 85 van 85 boekingen, waarvan 17 correcties met een negatief bedrag; geen weigering |
| Sluit | elke boeking sluit op nul |
| Herkansing | drie boekingen nog een keer aangeboden: drie keer dezelfde boeking, niets dubbel |
| Saldi teruggelezen | per omzetrekening, btw-rekening en betaalrekening op de cent gelijk aan de dagrijen |
| Naast Moneybird | zelfde aantal, zelfde totaal inclusief btw, zelfde betalingen per rekening; Moneybird heeft over de maand zes cent meer btw op het lage tarief |

Het verschil met Moneybird komt uit de rekenwijze: Moneybird rekent de btw zelf uit de prijs inclusief per factuur, MadeFlow per bon. Bij Exact met ons eigen btw-bedrag is er geen verschil; zodra Exact zelf rekent uit een inclusief-code (het besluit in ADR-0021) is een verschil van deze orde te verwachten en moet de natelling het als verklaard tellen.

Niet gedekt door deze maand: pin via een terminal, tafels, fooi en een ruil tussen tarieven. Die komen uit nagespeelde dagen. De betaalrekeningen waren bestaande tussenrekeningen van de testadministratie; een eigen rekening aanmaken via de API werd geweigerd. Dezelfde maand gaat opnieuw door de keten zodra Exact vanaf de boekingenlijst verstuurt.

## Proeven voor de verzenddeur (23 november 2026)

De zeven proeven uit ADR-0021 regel 7, tegen de testadministratie. Vier komen uit losse boekingen, drie uit de maandproef hierboven.

| Nr | Proef | Uitkomst |
|---|---|---|
| 1 | Tweede boeking met hetzelfde nummer in hetzelfde dagboek | Geweigerd; opzoeken op nummer en dagboek geeft de eerste terug (maandproef: drie herkansingen, drie keer dezelfde boeking). Ook nadat de eerste is verwerkt (23 november, een al verwerkte proefboeking in het gewone memoriaal, zonder btw): geweigerd met "Boekstuknummer: ... In gebruik", en opzoeken geeft de verwerkte boeking terug (status 50). |
| 2 | Is het nummer uniek per dagboek, of per dagboek en boekjaar | Per dagboek en boekjaar. Zolang boekjaar 2027 niet bestond werd een boeking met een datum in 2027 geweigerd ("Verplicht: Boekjaar", zie onder). Nadat het jaar in Exact was aangemaakt (23 november) werd nummer 966 in het dagomzetdagboek aangenomen met een datum in 2027, terwijl 966 in 2026 al bestond. Opzoeken op nummer en dagboek geeft dan twee boekingen terug; de verzenddeur zoekt daarom op nummer, dagboek en boekjaar. Bij het aanmaken van een boekjaar stelt Exact per dagboek een eerste boekstuknummer voor (jaar, dagboek, volgnummer); MadeFlow stuurt zijn eigen nummer mee en gebruikt die reeks niet. |
| 3 | Opzoeken geeft boekdatum en per regel rekening, btw-code en bedragen | Ja: `GeneralJournalEntryLines` en `TransactionLines` geven rekening, bedrag, btw-bedrag, btw-code, datum en periode. |
| 4 | Opzoeken in een leeg dagboek | Geeft een lege lijst. Die is niet te onderscheiden van "geen leesrecht"; de proef-aanroep met een bekende uitkomst (een boeking die er zeker staat) geeft in dezelfde sessie wel een rij. Zonder die tweede aanroep is leeg geen bewijs. |
| 5 | Negatieve boeking (correctie) | Aangenomen en sluit: 17 correcties in de maandproef, met exclusief-codes en ons eigen btw-bedrag. Met een inclusief-code is dit op 22 november los getoetst voor een positieve dag; de negatieve met inclusief-code volgt bij de inrichtkaart. |
| 6 | Ruil tussen tarieven zonder betaalregel | Aangenomen en sluit: alleen twee omzetregels, de ene positief en de andere negatief, elk met zijn btw. |
| 7 | 0%-regel zonder btw-code | Aangenomen en sluit; Exact zet btw 0 en laat de code leeg. |

**Boekjaar moet bestaan.** Een boeking met een datum in een boekjaar dat in de administratie nog niet is aangemaakt wordt geweigerd ("Verplicht: Boekjaar"). Voor een zaak die in een nieuw jaar begint moet dat boekjaar vóór de eerste boeking in Exact zijn aangemaakt; dit hoort op de inrichtlijst. De weigering komt als tekst van Exact bij de bakker terecht.

## Proef: de nieuwe boekvorm door de echte stekker (24 november 2026)

Eén dagomzet en één herkansing tegen de testadministratie, met de stekker van stap 11 en de verzenddeur (opzoeken, boeken, vergelijken). De regel is opgebouwd zoals `record_entry` hem maakt: twee rubrieken op het lage tarief, één op het hoge, een fooi op 0%, en drie boekgroepen. Geboekt in een vers dagboek ("MadeFlow dagomzet", aangemaakt met de knopfunctie van de inrichtkaart), met de inclusief-codes van de administratie.

| Toets | Uitkomst |
|---|---|
| Opzoeken vooraf | niets gevonden, met bewijs van leesrecht |
| Eerste poging | aangekomen, één boeking verstuurd |
| Herkansing | aangekomen met hetzelfde kenmerk, zonder een tweede boeking te versturen |
| Teruggelezen en vergeleken | boekdatum en elk bedrag per rekening en btw-code gelijk aan de regel |
| Btw door Exact berekend | 10,80 op 130,80 inclusief (laag) en 10,50 op 60,50 inclusief (hoog): gelijk aan wat MadeFlow per tarief had |
| Fooi | op de fooi-rekening, zonder btw-code, btw 0 |
| Tweede boeking rechtstreeks aangeboden | geweigerd met "Boekstuknummer: ... In gebruik"; er staat één boeking onder het nummer |

## Proef: een echte maand en twee echte ijssalon-dagen door de nieuwe keten (24 november 2026)

Stap 12 van `docs/plans/PLAN_BOEKINGENLIJST.md`. Alles ging door dezelfde keten als in productie: de dagrij wordt een boekingsregel (de veldenlijst van `record_entry`), de stekker bouwt de boeking, de verzenddeur zoekt op, boekt en vergelijkt. Geboekt in het proefdagboek van de testadministratie.

**Een echte maand van een bakkerij** (oktober 2026: 85 dagrijen waarvan 17 correcties, alleen bedragen per rubriek, tarief en betaalwijze):

| Toets | Uitkomst |
|---|---|
| Eerste ronde | 85 van 85 aangekomen, 85 boekingen verstuurd |
| Tweede ronde | 85 van 85 aangekomen met hetzelfde kenmerk, 0 boekingen verstuurd |
| Sluit | elke boeking sluit op nul |
| Betaalrekeningen | op de cent gelijk aan de regels |
| Omzet plus btw per tarief | op de cent gelijk aan het bedrag inclusief uit de regels |
| Btw hoog tarief | gelijk aan MadeFlow |
| Btw laag tarief | Exact rekent over de maand zes cent meer btw en zes cent minder omzet dan MadeFlow per bon berekende; precies het bedrag dat Moneybird voor dezelfde maand heeft |

De betaalwijze "afrekenen bij afhalen" uit oudere dagrijen is voor deze proef bij online gezet, zoals Moneybird boekt. Als boekgroep bestaat hij niet: een dagrij met die waarde wordt in productie niet vastgelegd.

**Twee echte dagen van een ijssalon** (het dienstrapport uit het huidige kassasysteem van de zaak, een zaterdag en een zondag in het hoogseizoen; alleen dagtotalen):

| Toets | Uitkomst |
|---|---|
| Vastleggen met de code van 24 nov | lukte voor geen van beide dagen: cadeaubon en pin via CCV bestonden niet als boekgroep (sinds COMMIT_21 en 22 wel) |
| Met die twee boekgroepen erbij (alleen in de proef), de zondag | aangekomen; herkansing verstuurt niets; Exact rekent dezelfde btw als het rapport van de zaak |
| Met die twee boekgroepen erbij, de zaterdag | geen boeking: er is die dag 105,00 meer betaald dan er omzet is, de regel sluit niet |

Wat de dagen laten zien: bijna alle omzet is laag tarief; knipkaarten staan bij verkoop als omzet; cadeaubon is een betaalwijze van enkele procenten van de dag; fooi wordt niet geregistreerd; en er zijn dagen waarop geld binnenkomt zonder omzet (vermoedelijk verkochte cadeaubonnen). De dagomzet van MadeFlow kent geen fooi zonder fooi-knop; cadeaubonnen wel, sinds COMMIT_22 (hieronder).

## Teruglezen (ADR-0021 aanvulling 26 november 2026)

Wat een aangekomen boeking daarna in Exact doet, en welke btw Exact rekende.

- `AccountingReadback` (`orders/models/accounting_entry.py`): een rij per boekingsregel als er iets veranderd is: kenmerk, status in Exact (open, verwerkt, verdwenen), per rekening en btw-code het bedrag inclusief, per btw-code de btw van Exact, de regel-id's en of het gelijk is aan de regel. Alleen toevoegen, net als de lijst (model en database). Het verwijderen van een hele bakkerij neemt ze mee.
- `AccountingReadCursor`: per bakkerij, pakket en administratie het tijdstempel tot waar gelezen is, voor de regels en voor de verwijderingen apart. De enige rij die wijzigt.
- `orders/services/providers/exact_readback.py`, `read_back(config)`: leest `sync/Financial/TransactionLines` en `sync/Deleted` vanaf het tijdstempel (hooguit 50 pagina's per soort per nacht), en leest daarna elke eigen boeking opnieuw die gewijzigd is, waarvan een regel verwijderd is, of die nog nooit is teruggelezen (status uit `CashEntries`, regels uit `CashEntryLines`, sinds PLAN_EXACT_KASBOEK 7 dec 2026; een kasboekregel met btw-code komt terug als exclusief plus `AmountVATFC`, en inclusief is de som). Vergelijkt per rekening en btw-code het bedrag inclusief en de boekdatum met wat er bij het versturen werkelijk heen ging: de snapshot op de rij "gestart" van de geldende aangekomen poging (`AccountingDelivery.booking`, sinds 26 november). Zonder snapshot (met de hand verklaard, of ouder) met wat de stekker nu uit de regel bouwt. Ook de btw telt: per btw-code hoort Exact bedrag x tarief / (1 + tarief) te rekenen met het tarief achter de code waarmee verstuurd is, met een cent speling per regel; meer is "gewijzigd" (een met de hand aangepast btw-bedrag, keuze eigenaar 26 nov, 2a; `exact_vat.py`). Op grootte vergeleken. In een kasboekregel staat de btw van omzet positief (proef 7 dec 2026: 66,06 bij 800 inclusief 9%).
- Niet op id gevonden: opzoeken op het kenmerk `[MF <id>]` in de omschrijving, met een vers leesbewijs (niet dat van het versturen). Aantoonbaar weg is "verdwenen"; onder een ander kenmerk wordt die boeking gelezen. Een lege lijst zonder leesbewijs is "niet teruggelezen", nooit "verdwenen".
- Onderhoud, limiet of geen toegang: "niet teruggelezen" met de reden; het tijdstempel blijft staan.
- Een latere wijziging van de inrichting (bijvoorbeeld een andere omzetrekening) geeft daardoor geen afwijking: alleen wat in Exact zelf veranderde telt (koude blik 26 november).
- Welke boeking gelezen wordt volgt het kenmerk waaronder hij voor déze poging het laatst gevonden is; een terugleesrij van vóór de poging telt niet (een handboeking die met de hand is verklaard wordt dus gewoon gelezen). Verdwenen blijft verdwenen tot er een nieuwe aangekomen poging is. Kenmerken worden zonder hoofdlettergevoeligheid vergeleken.
- Eén boeking stopt de run niet: een kenmerk dat geen Exact-id is, of een boeking zonder snapshot die niet meer op te bouwen is, wordt een regel in de mail en de rest gaat door. Bij zo'n boeking zonder snapshot blijft het tijdstempel staan, zodat hij elke nacht terugkomt tot hij te vergelijken is. "Verdwenen" vaststellen bouwt de boeking nooit op, ook niet zonder snapshot.
- Een terugleesrij van vóór de geldende aangekomen poging telt nergens: niet voor wat gelezen wordt, niet voor "ongewijzigd" en niet in de melding (koude blik ronde 3).
- Exact eist een `L` achter een tijdstempel boven een Int32 (gevonden bij de directe toets van 26 november).
- In de nachtketen (`generate_daily_revenue`, 22:30, dus buiten het onderhoud van 04:00): per bakkerij na het versturen en vóór de natelling, alleen voor een pakket met `capabilities.read_back` (nu alleen Exact). De afspraak per pakket heeft daarvoor `read_back(config) -> str`: leeg als alles gelezen is, anders de reden.
- Verdwenen, gewijzigd, nog te verwerken en een inrichting die later onvolledig wordt gaan naar de bakker zelf (bel, kaart en mail; keuze eigenaar 26 nov), zie `docs/features/boekhoud-sync-zichtbaarheid.md`. De nachtmail aan beheer houdt alleen "Niet (volledig) teruggelezen" met de reden.
- Te bewijzen in de proefmaand (COMMIT_19): een boeking in Exact met de hand wijzigen, verwerken, verwijderen, en een tweede run die niets nieuws bewaart.


## Eindtoets per maand

`orders/services/providers/exact_month_check.py`, `check_month(config, maand)`; beheercommando `python manage.py check_exact_month --tenant <slug> --maand JJJJ-MM`. Alleen lezen.

- Leest de regels van het kasboek over die boekperiode (`financialtransaction/TransactionLines`, filter op dagboek, boekjaar en periode). Niet `ReportingBalance`: daar tellen boekingen van anderen op dezelfde rekening mee, en het is per rekening, niet per btw-code. In het kasboek boekt ook de boekhouder (kasuitgaven), en er staan kastellingen en ontvangsten: alleen regels met het kenmerk van een dagomzet (`[MF <id>]`) tellen. De tegenregels die Exact bij elke regel op de kasrekening zet tellen niet; de kasrekening leest de toets rechtstreeks uit het dagboek (`financial/Journals`, `GLAccount`), wat meteen het leesbewijs is. In `TransactionLines` staat het grootboekteken (debet plus); de toets draait dat om naar het teken van de kasboeking (proef 7 dec 2026).
- Per rekening en btw-code het bedrag inclusief: wat er voor de maand verstuurd is (snapshot van de geldende aangekomen poging) tegenover Exact, op de cent. Exact splitst een inclusief-code in omzet exclusief met het btw-bedrag ernaast en een losse btw-regel; de losse regel telt niet nog eens.
- Per btw-code waarmee verstuurd is (ook uit de snapshot) de btw: wat MadeFlow per bon rekende tegenover wat Exact rekende. Een later gewisselde code verschijnt dus niet als afronding. Het verschil (afronden per bon tegenover over het dagtotaal, ADR-0021 regel 5) staat er altijd bij met het bedrag. Boven 1 euro per btw-code per maand is het geen afronden meer maar "verschil" (met de hand aangepast in Exact, of een ander percentage achter de code; keuze eigenaar 26 nov, 2a).
- Een dagomzet van de maand die niet is aangekomen maakt de uitkomst "verschil", nooit "klopt": geteld zoals de nachtelijke melding (`waiting_to_report`, zonder nuldagen), plus dagomzetten zonder regel (bijvoorbeeld een betaalwijze buiten de boekgroepen). Een regel zonder snapshot die niet op te bouwen is geeft een regel en "verschil", niet "niet uitgevoerd".
- Het aantal boekingen dat in Exact nog open staat: die tellen pas mee in de aangifte na verwerken.
- Een maand die eindigt vóór de startdatum wordt geweigerd. Exact onbereikbaar, of het kasboek niet te lezen: "niet uitgevoerd".
- Elke nacht (17b, keuze eigenaar 26 nov): in de keten na het teruglezen voor de vorige en de lopende maand vanaf de startdatum (`run_month_checks`, via `check_months` in de afspraak per pakket). De uitkomst staat als bevinding (`AccountingDriftFinding`, soort `exact_month`, per maand) op Rapportage > Boekhouding-controle, net als de Moneybird-eindtoets. "Niet uitgevoerd" wist nooit een eerder gevonden verschil, staat open op de controlepagina (nooit "alles sluit aan") en staat ook in de beheermail. Een maand met een verschil of "niet uitgevoerd" wordt elke nacht opnieuw getoetst tot hij klopt, ook buiten het venster (zoals Moneybird). Een verschil is te verklaren ("Dit klopt, niet meer melden") op de afwijking in totaal: de som van de verschillen zonder teken; verandert die, dan komt hij terug. Een niet aangekomen dag is niet te verklaren (koude blik ronde 4). Is Exact niet (meer) gekoppeld, bijvoorbeeld na een wissel naar Moneybird, dan tellen deze bevindingen niet mee in de bel en staan ze niet open op de controlepagina; ze komen terug als Exact opnieuw gekoppeld wordt (6h, `_current_findings` in `accounting_drift.py`). Andersom net zo: de Moneybird-bevindingen (dagomzet, factuur, btw-rapport, ongecategoriseerd) tellen alleen bij een Moneybird-koppeling, en ontkoppelen sluit ook de bel van de Moneybird-controle.

Voorbeeld (oktober 2026 van de proef van 24 november, dagboek 92 van de testadministratie, alleen gelezen op 26 november):

```
proefbakkerij 2026-10: klopt
  - Btw 9% (code 3): MadeFlow 746,29, Exact 746,35, verschil 0,06; afronden per bon tegenover over het dagtotaal.
  - Btw 21% (code 4): MadeFlow 85,91, Exact 85,91, verschil 0,00.
  - 85 boekingen staan in Exact nog open; ze tellen pas mee in de btw-aangifte als ze verwerkt zijn.
```

## Proef: teruglezen en saldi, alleen lezen (26 november 2026)

Tegen de testadministratie, niets geboekt. Voor het teruglezen (ADR-0021, aanvulling van 26 november) en de eindtoets per maand.

| Vraag | Uitkomst |
|---|---|
| Wat geeft `sync/Financial/TransactionLines`? | Elke regel van de hele administratie met tijdstempel, boeking (`EntryID`, nummer, dagboek), rekening, bedrag, btw-bedrag, btw-code, status (20 open, 50 verwerkt). 701 regels in één pagina. |
| Filteren op dagboek? | Geweigerd: "Filtering on these fields is not supported: JournalCode". Alleen op tijdstempel; MadeFlow kiest zelf. |
| Hoe staat een inclusief-code erin? | Gesplitst: de omzetregel exclusief met het btw-bedrag van Exact ernaast, plus een losse btw-regel op de btw-rekening met hetzelfde regelnummer. Een bedrag inclusief van 60,50 op code 4 wordt -50,00 omzet (btw -10,50) en -10,50 btw. |
| En in de boekingsregels zelf (`GeneralJournalEntryLines`)? | Eén regel per ingevoerde regel, met het bedrag inclusief (-60,50) en de btw van Exact (-10,50). Daar vergelijkt MadeFlow, net als bij het versturen. |
| Zijn de regel-id's gelijk? | Ja: de id's uit `GeneralJournalEntryLines` staan ook in het sync-endpoint; de btw-regels hebben een eigen id. |
| Wat geeft `sync/Deleted`? | Per verwijdering soort, sleutel en datum. Na het verwijderen van een proefboeking op 23 november: drie keer soort 1 (de regels), met sleutels die niet meer in de regels staan. |
| Wat geeft `financial/ReportingBalance`? | Per rekening, jaar en periode het saldo, met status (20 open, 50 verwerkt) als aparte rij en het aantal regels. Open boekingen tellen dus mee, maar apart herkenbaar. |
| Kosten | Vier leesrondes, samen ongeveer 15 aanroepen; limiet daarna 56 per minuut en 4.996 per dag over. |

## Proefmaand op de feature-server (COMMIT_19)

Eén maand op de feature-server (`https://www-feature.madeflow.nl/oauth/callback/exact/` als terugadres van de testapp, alleen om te testen) met een proefbakkerij tegen de eigen testadministratie, verzonnen klanten. De proef toetst wat er nu af is: dagomzet, herkansen, teruglezen, eindtoets, ontkoppelen en opnieuw koppelen. Stopregel (eigenaar 29 nov): een afwijking krijgt een oorzaak; we bouwen alleen bij wat een echte klant raakt of stil geld fout zet.

Rekenvoorbeeld voor een dag: pin 100,00 en contant 50,00, alles op 9%. Verwacht in Exact: pinrekening debet 100,00, contant-rekening debet 50,00, omzet 9% credit 137,61 exclusief met btw 12,39 (Exact rekent de btw uit 150,00 inclusief).

| # | Scenario | Wat we doen | Verwachte stand |
|---|---|---|---|
| 1 | Elke betaalmethode | Een week bestellingen met contant, pin, online (Mollie) en bitcoin, op 9% en 21%, en een fooi | Per dag één memoriaal; elke betaalrekening debet het betaalde bedrag; per tarief de omzet inclusief; fooi op de fooi-rekening; som debet gelijk aan som credit |
| 2 | Order wijzigt na de dagboeking | Een afgehaalde bestelling achteraf verlagen | Een correctie met eigen boekdatum en negatieve bedragen; de oorspronkelijke boeking blijft staan |
| 3 | Afgebroken aanroep | Tijdens een nachtrun de verbinding verbreken (of de token laten verlopen) | De poging staat op "onbekend" of "mislukt"; de volgende run zoekt eerst op en boekt hooguit één keer |
| 4 | Tweede volledige run | `generate_daily_revenue` twee keer achter elkaar | De tweede run boekt niets en bewaart geen nieuwe terugleesrijen |
| 5 | Teruglezen | In Exact één boeking met de hand wijzigen, één verwerken, één verwijderen | De bakker krijgt "gewijzigd" en "verwijderd" in bel, kaart en mail; verwerkt telt niet meer als open |
| 6 | Ontkoppelen en opnieuw koppelen | Ontkoppelen, twee dagen wachten, dezelfde administratie opnieuw koppelen | Inrichting behouden; de twee dagen wachten op "stuur ze" of "zelf boeken" (6k) |
| 7 | Boekhouder met twee zaken | Een Exact-gebruiker met twee administraties koppelt twee proefbakkerijen | Elke bakkerij kiest haar eigen administratie; boekingen landen alleen in die administratie |
| 8 | Eindtoets | `check_exact_month` over de proefmaand, na verwerken in Exact | "klopt": btw per tarief gelijk op afronden na (onder 1 euro), geen open boekingen, geen niet aangekomen dag |

Nog niet in deze proef (nog niet gebouwd of uit): facturen en creditnota's (staan uit voor Exact, zie hun sectie), een factuur betaald via de betaallink (COMMIT_12), betaald per bank en afgeletterd (COMMIT_15, gebouwd 30 nov, nog niet op de feature-server), de webhook (COMMIT_16), de pdf bij de boeking (COMMIT_11), wisselen van pakket met een startdatum (Moneybird-testadministratie nodig).

Vastleggen per scenario: de uitkomst naast de verwachting, schermbeelden van het btw-overzicht in Exact en van de inrichtkaart (kopregel met de naam van de eigenaar bijsnijden), en elke afwijking met oorzaak.

**Uitkomst 29 november 2026** (proefbakkerij `exactproef-feature`, administratie Proefadministratie, dagboek 92). In plaats van een maand te wachten: startdatum 1 november, 13 verzonnen dagomzetten van 2 t/m 13 november (9% en 21%, contant, pin, online, bitcoin, fooi, een correctie) en de nachtrun met de hand (keuze eigenaar 29 nov).

| # | Uitkomst |
|---|---|
| 1, 4 | 13 van 13 aangekomen; een tweede run boekte niets |
| 8 | Eerst "verschil": een proefboeking uit de spike (24110001, 24 november) stond nog in dagboek 92; de eindtoets noemde hem per rekening. Na verwijderen: "klopt", btw 9% en 21% op de cent gelijk |
| 5 | Boeking 46 met de hand gewijzigd, 55 verwijderd, de rest verwerkt: de nachtrun gaf "gewijzigd" 1, "verwijderd" 1, nog te verwerken 0, en beide bellen. De eindtoets gaf daarna precies die twee verschillen. Geen mail: de proefbakkerij heeft geen meldadres |
| 6 | Ontkoppeld via de kaart, 14 en 15 november ontstonden terwijl hij uit stond, opnieuw gekoppeld: de balk noemde beide dagen, de bel "2 dagen wachten op jouw keuze"; na "Stuur ze" kwamen ze aan, met naam in het activiteitenlog. **De inrichting bleef niet bewaard**: ontkoppelen wist alle sleutels, dus ook de 11 keuzes van de kaart (de regel "opnieuw koppelen behoudt de inrichting" hieronder klopt alleen voor opnieuw inloggen terwijl hij gekoppeld is). Geen geldfout: zonder inrichting wacht alles Hersteld 1 dec 2026: de inrichting blijft nu staan. |
| 2 | Twee echte balie-bestellingen van 16 november (pin) geboekt; daarna een geannuleerd via `handle_order_cancellation_for_daily_revenue` (de route van de statuswissel, zonder de mail aan de klant): een correctie van -10,90 met boekdatum van vandaag, aangekomen. De eindtoets daarna: alleen de verschillen van scenario 5, de nieuwe boekingen sluiten |
| 3, 7 | Niet op de server: gedekt door de storingstests en de spike |

Bijvangst: de nachtelijke natelling meldt elke proefdag (lijst tegenover bestelregels 0,00), omdat de proefdagen zonder bestellingen zijn gemaakt. Dat is de proefopzet, geen fout.

## Waar de code leeft

- Client: `orders/services/providers/exact_client.py`
- Dagomzet: `orders/services/providers/exact_daily_revenue.py`; facturen: `exact_invoices.py`; ontvangsten: `exact_payments.py` (vastleggen in `orders/services/invoice_receipts.py`); inrichting: `exact_setup.py`
- Rekeningen ophalen en verbinding testen: `orders/services/providers/exact.py`
- Fixtures met echte responsvormen: `orders/tests_exact_fixtures.py`

## Hoe testen

```bash
python manage.py test orders.tests_exact_client orders.tests_services_exact_token_chain orders.tests_exact_sync --keepdb -v1
```

De tests gebruiken responsvormen die zijn opgenomen uit de proef (beide lijstvormen, de 429 met lege body, de invoerfout als 500). Geen zelfbedachte vormen: dat verborg bij Moneybird drie keer maandenlang een fout.

## Niet doen

- Geen aanroep naar Exact buiten de client om.
- Geen herkansing op 4xx.
- Een lege lijst nooit lezen als "bestaat niet" zonder de proef-aanroep.

## Administratie kiezen (3 dec 2026)

Bij een eerste koppeling kiest de eigenaar de administratie altijd zelf, ook als de login er maar één ziet (`begin_connection`). Een login die toevallig alleen bij een andere zaak kan, koppelde eerder stil de verkeerde. Vanzelf alleen als er één is én die al bekend was: gebonden, of er is al geboekt (dan weigert `_bind` een andere). De keuze staat in de koppelstap van de wizard en op Instellingen > Boekhouding. Tests: `orders.tests_services_exact_connect`.

SnelStart-bevriezing (tot 21 dec 2026): V6 raakt van de bevroren bestanden alleen `orders/models/accounting.py` (veld `approval_pending`, standaard uit, migratie 0129). `accounting_sync.py` is bewust ongewijzigd gebleven.
