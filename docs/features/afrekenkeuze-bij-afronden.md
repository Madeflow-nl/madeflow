# Afrekenkeuze bij afronden

## Wat

Een bestelling die als "niet betaald" is ingevoerd (of zonder betaalwijze), kan alleen worden
afgerond als vaststaat hoe hij is afgerekend. Vier keuzes:

| Keuze | Wat er gebeurt |
|---|---|
| Contant betaald | Betaling wordt vastgelegd zoals aan de kassa; de bestelling komt in de dagomzet |
| Gepind zonder kassa | Idem, als pin |
| Op rekening | De betaalwijze wordt "op rekening"; de bestelling loopt mee in de factuurronde |
| Geen omzet | Er wordt niets geboekt; de reden, wie het koos en wanneer worden vastgelegd |

## Waarom

Zonder deze keuze kwam zo'n bestelling in geen dagomzet en op geen factuur, zonder dat iemand
het zag. Bij een bakkerij ging het in een half jaar om 45 bestellingen: betaald met pin maar
nooit geboekt, contant betaald zonder dat de betaling was gemarkeerd, vrijwilligersvergoeding,
een gift, en een dubbel ingevoerde bestelling.

De regel erachter: elke afgeronde bestelling heeft precies één thuis. Een dagomzet, een factuur,
of een benoemde reden waarom er geen omzet is.

## Regels

- De weigering zit in `OrderStatusService.transition` naar afgerond en vraagt aan
  `orders/services/order_settlement.py` (`needs_settlement`) of er nog een keuze nodig is.
- Geen keuze nodig: elke andere betaalwijze, bedrag nul, een betaalde betaling op de
  bestelling, een factuur, een splitsing, geïmporteerde historie.
- "Afrekenen bij afhalen" (`cod`) vraagt de keuze ook, sinds 23 nov 2026. Het is een belofte
  en geen betaling: zonder vastgelegde betaling boekte de dagomzet het bedrag op de
  tussenrekening van Mollie, waar nooit een uitbetaling tegenover komt (bij één bakkerij
  ongeveer vijf bestellingen per maand). Rekent de klant af aan de kassa, dan is er een
  betaling en komt de vraag niet. De keuze geldt alleen vóór het afronden: een al afgeronde
  bestelling staat in de dagomzet en krijgt de vraag niet achteraf. Bij "geen omzet" wordt
  de betaalwijze "niet betaald", zodat de dagomzet hem niet meetelt.
- Een webhook (betaling, vervoerder) wordt niet tegengehouden: dat is de werkelijkheid. Wat dan
  zonder thuis overblijft, meldt de nachtelijke controle.
- Een bijbetaling op een wijziging telt niet als afrekening.

## Redenen bij "Geen omzet"

Elke bakkerij beheert haar eigen lijst (`NoRevenueReason`). De eerste keer staat er een
standaardlijst: vrijwilligersvergoeding, gift, eigen gebruik, oninbaar, dubbel ingevoerd. Voor
een uitzondering volstaat een vrije toelichting; een reden of een toelichting is verplicht.
De naam van de reden wordt bij het kiezen meegeschreven (`OrderNoRevenue.reason_label`), zodat
een oude keuze leesbaar blijft als de bakkerij de reden later hernoemt of uitzet.

## Waar

- Model: `orders/models/no_revenue.py`
- Service: `orders/services/order_settlement.py`
- Telling van wat geen thuis heeft: `orders/services/accounting_home_check.py`
- Plan: `docs/plans/PLAN_BOEKING_GATEN.md`

## Gedrag van de service

- `settle(order, keuze, actor=..., reason=..., note=...)` legt de keuze vast binnen één
  transactie met een slot op de bestelling; een tweede aanroep wordt geweigerd ("al afgerekend").
- Een reden van een andere bakkerij of een uitgezette reden wordt geweigerd.
- Elke keuze komt in het activiteitenlog als `order_settlement_chosen`, met de keuze, de reden
  en de toelichting.
- De thuis-telling (`accounting_home_check`) ziet een vastgelegde reden als thuis: zo'n
  bestelling verschijnt niet meer onder "afgerond zonder afrekening".
- De foutmeldingen van de service zijn Nederlands en nog niet vertaald; het scherm dat de keuze
  vraagt krijgt eigen, vertaalde teksten.

## Scherm (orderdetail)

- Afronden van een niet-betaalde bestelling opent het venster "Hoe is deze bestelling
  afgerekend?" (`templates/orders/detail/_modal_settlement.html`). Dat geldt voor elke weg naar
  afgerond op de orderdetail: de statusbalk en "Andere status...". De view stuurt terug met
  `?afrekenen=1` en rondt niets af zolang er geen geldige keuze is.
- Contant, pin en op rekening zijn één klik; "Geen omzet" vraagt een reden uit de keuzelijst.
  De laatste keuze is "Anders..."; pas dan verschijnt het invulveld voor een eigen toelichting
  (besluit eigenaar 22 nov 2026). De knop blijft uit tot er iets gekozen is. Vastleggen en
  afronden gebeuren in dezelfde handeling.
- De betaalkaart toont daarna "Geen omzet" met de reden en de toelichting.
- Formulier: `orders/forms_settlement.py`. View-helper: `orders/views/order_settlement.py`.
- Teksten in vier talen: batches BG04T001 en BG04T002.
- Voor een bestelling met een gewone betaalwijze kost dit geen extra databasevraag.

## Bulkactie "Voltooien" (bestellijst)

- De bulkactie rondt af wat kan. Een niet-betaalde bestelling is geen fout: hij komt terug in
  `needs_settlement` en de lijst toont hem direct in een paneel boven de bestellingen, met per
  rij een keuzelijst (contant, pin, op rekening, en "Geen omzet: <reden>" per reden van de
  bakkerij) en de knop "Afronden".
- Elke rij post naar `orders:settle_api` (`orders/views/order_settlement_api.py`), dat de keuze
  vastlegt en de bestelling afrondt. De andere bestellingen worden hierdoor niet tegengehouden.
- Een eigen toelichting ("Anders...") gaat via de bestelling zelf; elke rij heeft daarvoor
  naast Afronden de knop "Ga naar bestelling", die het keuzevenster opent. Keuzelijst en
  beide knoppen zijn even hoog en in de stijl van Bestellingen (21 dec 2026).
- Teksten in vier talen: batch BG04T003.

## Achteraf kiezen

Een bestelling die al afgerond is zonder afrekening (van voor deze regel) houdt in de betaalkaart de regel "Nog niet afgerekend" met de knop "Afrekening kiezen". Die opent hetzelfde venster; de keuze wordt vastgelegd zonder dat de status verandert. Let op bij contant of pin op een oude bestelling: de nachtrun kijkt zeven dagen terug, dus een oudere dag krijgt die omzet pas via de inhaalrun.

## Lijst "Zonder boeking"

Rapportage, knop "Zonder boeking" (alleen de eigenaar): wat in geen dagomzet en op geen factuur staat, per soort, oudste bovenaan. Een rij "Afgerond zonder afrekening" opent de bestelling met het keuzevenster. De lijst toont alleen wat al geboekt had moeten zijn: een bestelling telt vanaf de dag na afronden (de dagomzet van 22:30 dekt tot en met gisteren), een factuur na de wachttijd van de ingestelde boekfrequentie (direct en dagelijks 1 dag, wekelijks 8, maandelijks 32). Boekt de bakkerij met de hand, dan vallen de factuursoorten weg.

Code: `orders/services/accounting_home_check.py` (`due_findings`), `orders/views/accounting_home_rows.py`, `orders/views/accounting_home_list.py`.

## Nachtelijke melding

Elke nacht om 23:20 (na de dagomzet van 22:30) telt `check_boeking_thuis` per bakkerij wat op de lijst staat. Staat er iets, dan krijgt de bakkerij één melding in de bel, "N bestellingen en facturen zonder boeking", met het totaalbedrag en een link naar de lijst. De melding werkt zichzelf elke nacht bij en sluit vanzelf als de lijst leeg is; wegklikken kan niet. Mislukt de controle voor een bakkerij, dan krijgt die de melding "Controle op boekingen is niet gelukt" en gaat de run door voor de andere. `--dry-run` toont alleen de telling.

De cron plant in UTC (de `TZ` in de crontab geldt alleen voor de taak zelf): de dagomzet loopt om 22:30 UTC, de controle om 23:20 UTC. In de wintertijd is dat 23:30 en 00:20 lokaal, aan weerszijden van middernacht. Daarom nemen de controle en de lijst hun "vandaag" van `dagomzet_vandaag()` (de lokale datum van de laatste dagomzetrun) en niet van de klok. Anders meldde de controle een kassabetaling van de dag zelf al als "zonder boeking" (KRS-2026-3361, 26 dec 2026).

Het advies hangt sinds 3 dec 2026 af van wat er op de lijst staat. Bij bestellingen: kies hoe hij is afgerekend. Bij facturen: kijk waarom hij niet is geboekt. Is de koppeling kapot (`accounting_connection_broken`, zie `alerts.md`), dan staat er eerst opnieuw koppelen; staan er alleen facturen of hun correcties, dan zegt ook de titel dat en linkt de melding naar Instellingen > Boekhouding. De bel toont de tekst nu ook, niet alleen de titel.

Code: `orders/services/accounting_home_alert.py`, `orders/management/commands/check_boeking_thuis.py`, `scripts/crontab`.

## Gift aan een klant op rekening

Een bestelling op rekening heeft geen afrekenkeuze nodig: de factuurronde pakt hem. Zolang hij nog niet gefactureerd is, kan hij wel als "geen omzet" worden vastgelegd, bijvoorbeeld bij een gift aan een vaste klant (`can_waive_on_account`). De betaalwijze blijft "op rekening", de reden komt in de betaalkaart, en de factuurronde slaat hem daarna over (`OrderQuerySet.billable`). Voorlopig alleen via de inhaalrun (`--geen-omzet`); een knop op de bestelling is er nog niet.

## Inhaalrun

`inhaal_boeking_gaten --tenant <slug> --vanaf JJJJ-MM-DD --tot JJJJ-MM-DD` geeft oude gevallen alsnog een thuis. Zonder `--uitvoeren` is het een proefstand: de lijst van wat er zou gebeuren, er wijzigt niets. Met `--uitvoeren` gebeurt precies die lijst:

- elke dag met een betaalde bestelling zonder thuis krijgt opnieuw zijn dagomzet; staat die dag al in de boekhouding, dan wordt het een plus-correctie met de boekdatum van vandaag. Alles wat die dag nog mist komt mee, en staat in de proefstand;
- `--contant NR,NR` legt die bestellingen vast als contant betaald, waarna ze in de dagomzet van hun dag komen;
- `--geen-omzet NR,NR --reden "Gift" --toelichting "..."` legt de reden vast, met de toelichting erbij op de bestelling;
- betaalde facturen die nooit zijn klaargezet gaan naar de boekhouding, zonder mail. Bij de frequentie "direct na elke factuur" is dat meteen. Een factuur waarvan de bestelling ook in een dagomzet staat, wordt geweigerd.

`--tot` mag hooguit eergisteren zijn; gisteren en vandaag zijn van de nachtrun. Een geweigerde regel stopt het uitvoeren. Een tweede run vindt niets meer. De dagomzet gaat met de nachtrun van 22:30 naar het boekhoudpakket. De run staat in het activiteitenlog als `accounting_catchup_executed`.

Code: `orders/services/accounting_catchup.py`, `orders/management/commands/inhaal_boeking_gaten.py`.

## Beheer van de redenen

Instellingen, tab Facturatie, kaart "Redenen voor geen omzet" (alleen de eigenaar). Per reden een naam met "Opslaan" en "Uitzetten"; onderaan een veld om een reden toe te voegen. Een reden wordt nooit verwijderd, alleen uitgezet: hij is dan niet meer te kiezen bij afronden, en een bestelling die hem al had houdt haar eigen kopie van de naam. Een naam mag binnen één bakkerij maar één keer voorkomen (hoofdletters tellen niet mee). Elke wijziging staat in het activiteitenlog als `no_revenue_reason_changed`.

Code: `orders/services/no_revenue_reasons.py`, `orders/views/no_revenue_reasons.py`, `templates/settings/_card_geen_omzet_redenen.html`.
